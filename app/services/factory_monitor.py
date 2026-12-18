"""Alert the owner only when the actual storage volume crosses its set threshold."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select

from app.database.models import AppSetting
from app.services.factory_alerts import FactoryAlertNotifier
from app.services.settings_service import get_setting, set_setting

logger = logging.getLogger(__name__)
POLICY_KEY = "factory_disk_warning_policy"
ACTIVE_KEY = "factory_disk_warning_active"
DEFAULT_THRESHOLD = 75
REARM_MARGIN = 2
MONITOR_LOCK = 226091843


@dataclass(frozen=True)
class DiskAlertPolicy:
    enabled: bool = True
    threshold_percent: int = DEFAULT_THRESHOLD


async def disk_alert_policy(session) -> DiskAlertPolicy:
    try:
        data = json.loads(await get_setting(session, POLICY_KEY, "{}"))
        enabled, limit = data["enabled"], data["threshold_percent"]
        if type(enabled) is bool and type(limit) is int and 1 <= limit <= 99:
            return DiskAlertPolicy(enabled, limit)
    except (KeyError, TypeError, ValueError):
        pass
    return DiskAlertPolicy()


async def save_disk_alert_policy(session, policy: DiskAlertPolicy) -> None:
    await set_setting(session, POLICY_KEY, json.dumps({
        "enabled": policy.enabled, "threshold_percent": policy.threshold_percent,
    }))


def _mountpoint(path: Path) -> bool:
    if path.is_mount():
        return True
    try:
        with Path("/proc/self/mountinfo").open() as entries:
            return any(
                re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4]) == str(path)
                for line in entries if len(fields := line.split()) > 5
            )
    except (OSError, UnicodeError):
        return False


def monitored_storage_root(root: Path, env: Mapping[str, str] | None = None) -> Path:
    """When Railway declares a volume, never silently measure its container instead."""
    env = os.environ if env is None else env
    mount = env.get("RAILWAY_VOLUME_MOUNT_PATH")
    if not mount:
        return root
    path = Path(mount)
    if not path.is_absolute() or path == Path("/") or ".." in path.parts:
        raise OSError("Invalid Railway volume mount")
    path = path.resolve(strict=True)
    if path == Path("/") or not _mountpoint(path):
        raise OSError("Railway data volume is not mounted")
    return path


class FactoryStorageMonitor:
    def __init__(
        self, bot, storage_root: Path, owner_ids: tuple[int, ...], interval_seconds: int = 900,
        *, session_factory=None,
    ):
        if interval_seconds < 60:
            raise ValueError("Monitoring interval must be at least 60 seconds")
        self._bot = bot
        self._root = Path(storage_root)
        self._interval = interval_seconds
        self._notifier = FactoryAlertNotifier(self._send, owner_ids, cooldown_seconds=60)
        self._sessions = session_factory
        self._task: asyncio.Task[None] | None = None
        self._active_locally = False
        self._probe_failed = False

    async def _send(self, uid: int, message: str) -> object:
        return await self._bot.send_message(uid, message)

    async def _warn(self, active: bool, config: DiskAlertPolicy, total: int, used: int) -> bool:
        # Compare bytes directly. Rounding for display must not affect the trigger.
        if not config.enabled or 100 * used <= max(0, config.threshold_percent - REARM_MARGIN) * total:
            return False
        if active or 100 * used <= config.threshold_percent * total:
            return active
        usage = f"{100 * used / total:.2f}".rstrip("0").rstrip(".").replace(".", ",")
        return await self._notifier.notify(
            "disk:threshold",
            f"⚠️ Food_Porn: диск заполнен на {usage}% (порог {config.threshold_percent}%). "
            "Проверь Mini CRM → Хранилище.",
        )

    async def _process(self, total: int, used: int) -> None:
        if self._sessions is None:
            self._active_locally = await self._warn(self._active_locally, DiskAlertPolicy(), total, used)
            return
        async with self._sessions() as session, session.begin():
            if session.get_bind().dialect.name == "postgresql" and not await session.scalar(
                select(func.pg_try_advisory_xact_lock(MONITOR_LOCK))
            ):
                return
            config = await disk_alert_policy(session)
            row = await session.get(AppSetting, ACTIVE_KEY)
            active = row is not None and row.value == "1"
            next_active = await self._warn(active, config, total, used)
            if next_active != active:
                if row is None:
                    session.add(AppSetting(key=ACTIVE_KEY, value="1"))
                else:
                    row.value = "1" if next_active else "0"

    async def check_once(self) -> int | None:
        try:
            total, used, _ = shutil.disk_usage(monitored_storage_root(self._root))
            if total <= 0 or not 0 <= used <= total:
                raise OSError("Disk capacity unknown")
        except (OSError, RuntimeError):
            if not self._probe_failed:
                logger.warning("Storage pressure probe unavailable; no volume alert sent")
                self._probe_failed = True
            return None
        self._probe_failed = False
        await self._process(total, used)
        return round(100 * used / total)

    async def _loop(self) -> None:
        while True:
            try:
                await self.check_once()
            except Exception:
                logger.exception("Unexpected storage monitor error")
            await asyncio.sleep(self._interval)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="factory-storage-monitor")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
