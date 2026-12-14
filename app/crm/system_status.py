"""Owner-only read-only snapshot. Build a response from explicit fields, never from env dumps."""

from __future__ import annotations

import asyncio
import os
import platform
import re
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import monotonic

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text

from app.config import Settings
from app.database.models import AIGenerationLog
from app.services.factory_alerts import disk_alert
from app.services.gift_concept import GIFT_CONCEPT_MODEL
from app.services.payment import PaymentService
from app.services.wayforpay import WayForPayService

STARTED = monotonic()
SAMPLE_SIZE = 250
PROBE_TIMEOUT = 2.5

RAILWAY_FIELDS = {
    "project": "RAILWAY_PROJECT_NAME",
    "service": "RAILWAY_SERVICE_NAME",
    "environment": "RAILWAY_ENVIRONMENT_NAME",
    "region": "RAILWAY_REPLICA_REGION",
    "volume_name": "RAILWAY_VOLUME_NAME",
}
MODEL_NAME = re.compile(r"(?:gpt[-.]|o[1-9]-?|dall-e-|tts-|sora-|whisper-|text-embedding-)[a-z0-9._-]{0,90}", re.I)
PLAIN_LABEL = re.compile(r"[\w ._/-]{1,90}")
REVISION = re.compile(r"[a-z0-9_]{1,64}", re.I)


def _label(value: str | None) -> str | None:
    return value if value and PLAIN_LABEL.fullmatch(value) else None


def _model(value: str | None) -> str | None:
    if not value:
        return None
    return value if MODEL_NAME.fullmatch(value) else "custom_model"


def _public_path(raw: str) -> str | None:
    path = Path(raw)
    if path.is_absolute() and raw != "/" and ".." not in path.parts and _label(raw):
        return raw
    return None


def railway_context(env: Mapping[str, str]) -> dict:
    result = {key: _label(env.get(name)) for key, name in RAILWAY_FIELDS.items()}
    sha = env.get("RAILWAY_GIT_COMMIT_SHA", "")
    result["commit"] = sha[:12] if re.fullmatch(r"[0-9a-f]{7,64}", sha, re.I) else None
    result["mount_path"] = _public_path(env.get("RAILWAY_VOLUME_MOUNT_PATH", ""))
    result["available"] = bool(result["service"] or env.get("RAILWAY_ENVIRONMENT_ID"))
    return result


def _mounts() -> set[str]:
    # Only mount points, never mount sources, host paths or filesystem options.
    try:
        with Path("/proc/self/mountinfo").open() as file:
            return {
                re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])
                for line in file if len(fields := line.split()) > 5
            }
    except (OSError, UnicodeError):
        return set()


def _disk_snapshot(settings: Settings, railway_mount: str | None) -> dict:
    mounts = _mounts()
    declared = Path(railway_mount) if railway_mount else None
    sources = {
        "project_storage": settings.storage_root,
        "uploads": settings.uploads_dir,
        "generated": settings.generated_dir,
        "cache": settings.cache_dir,
        "temporary": Path("/tmp"),
    }
    if declared is not None:
        sources = {"railway_volume": declared, **sources}
    disks = {}
    unavailable = []
    for label, path in sources.items():
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_dir():
                raise OSError("Not a directory")
            stat = resolved.stat()
            usage = shutil.disk_usage(resolved)
            real_mount = next(
                (p for p in (resolved, *resolved.parents) if str(p) in mounts or p.is_mount()), None,
            )
            mounted_railway = bool(declared and real_mount and real_mount == declared.resolve())
            # Same filesystem aliases appear once. Separate real mounts remain visible.
            group = (stat.st_dev, real_mount, usage.total)
            if group not in disks:
                percent = min(100, round(100 * usage.used / usage.total)) if usage.total else None
                alert = disk_alert(percent) if percent is not None else None
                disks[group] = {
                    "roles": [], "total_bytes": usage.total, "used_bytes": usage.used,
                    "free_bytes": usage.free, "percent": percent,
                    "pressure": alert[0].split(":", 1)[1] if alert else None,
                    "verified_railway_mount": mounted_railway,
                }
            disks[group]["roles"].append(label)
        except (OSError, ValueError, RuntimeError):
            unavailable.append(label)
    return {
        "filesystems": list(disks.values()),
        "unavailable": unavailable,
        "volume_state": (
            "not_declared" if declared is None else "verified"
            if any(d["verified_railway_mount"] and "railway_volume" in d["roles"] for d in disks.values())
            else "unverified"
        ),
    }


def _read_cgroup(name: str) -> str:
    try:
        with (Path("/sys/fs/cgroup") / name).open() as file:
            return file.read(80).strip()
    except (OSError, UnicodeError):
        return ""


def _positive(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdecimal() and 0 <= int(value) < 2**60 else None


@lru_cache(maxsize=1)
def _stack_versions() -> dict[str, str | None]:
    result = {}
    for package in ("aiogram", "fastapi", "sqlalchemy", "alembic", "pillow", "openai"):
        try:
            result[package] = _label(version(package))
        except PackageNotFoundError:
            result[package] = None
    return result


def _resources() -> dict:
    cpu = _read_cgroup("cpu.max").split()
    quota, period = map(_positive, cpu) if len(cpu) == 2 else (None, None)
    return {
        "python": platform.python_version(),
        "os": platform.system(),
        "architecture": platform.machine(),
        "process_uptime_s": max(0, int(monotonic() - STARTED)),
        "visible_cpu_count": os.cpu_count(),
        "cpu_quota_cores": round(quota / period, 2) if quota and period else None,
        "memory_current_bytes": _positive(_read_cgroup("memory.current")),
        "memory_limit_bytes": _positive(_read_cgroup("memory.max")),
        "ffmpeg_available": shutil.which("ffmpeg") is not None,
        "packages": _stack_versions(),
    }


@lru_cache(maxsize=1)
def _code_revisions() -> tuple[str, ...]:
    try:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
        return tuple(x for x in ScriptDirectory.from_config(config).get_heads() if REVISION.fullmatch(x))
    except Exception:
        return ()


async def _database(factory) -> dict:
    out = {"status": "unavailable", "dialect": None, "server_version": None,
           "latency_ms": None, "applied_revisions": None}
    start = monotonic()
    try:
        async with asyncio.timeout(PROBE_TIMEOUT), factory() as session:
            await session.execute(text("SELECT 1"))
            dialect = session.get_bind().dialect.name
            out.update(status="connected", dialect=dialect, latency_ms=max(0, round((monotonic() - start) * 1000)))
            if dialect == "postgresql":
                version = await session.scalar(text("SELECT current_setting('server_version')"))
                match = re.match(r"\d+(?:\.\d+){0,2}", version or "")
                out["server_version"] = match.group() if match else None
            revisions = await session.scalars(text("SELECT version_num FROM alembic_version"))
            out["applied_revisions"] = [x for x in revisions if REVISION.fullmatch(x)]
    except Exception:
        # A probe must not disclose exception text, hosts, connection URLs or database names.
        pass
    return out


async def _ai_activity(factory, now: datetime) -> list[dict] | None:
    # Bounded sample via the indexed primary key. Never select IDs of customers/orders,
    # prompts, vendor request IDs or details. No provider calls or costs are created.
    recent = select(
        AIGenerationLog.model_name, AIGenerationLog.created_at, AIGenerationLog.status,
    ).order_by(AIGenerationLog.id.desc()).limit(SAMPLE_SIZE).subquery()
    query = select(recent.c.model_name, recent.c.created_at).where(recent.c.status == "success")
    try:
        async with asyncio.timeout(PROBE_TIMEOUT), factory() as session:
            rows = (await session.execute(query)).all()
    except Exception:
        return None
    cutoff = now - timedelta(hours=24)
    models: dict[str, dict] = {}
    for value, created in rows:
        model = _model(value)
        if not model or not created:
            continue
        when = created.replace(tzinfo=UTC) if created.tzinfo is None else created.astimezone(UTC)
        if when < cutoff:
            continue
        item = models.setdefault(model, {"model": model, "calls": 0, "last_seen_at": when})
        item["calls"] += 1
        item["last_seen_at"] = max(item["last_seen_at"], when)
    return sorted(models.values(), key=lambda it: it["last_seen_at"], reverse=True)


def _configured(secret) -> bool:
    value = secret.get_secret_value().strip()
    return bool(value and value != "replace_me")


def _profile(settings: Settings, state) -> dict:
    payment = PaymentService(settings)
    pipeline = getattr(state, "pipeline", None)
    diagnostics = getattr(pipeline, "diagnostics", None)
    return {
        "configuration": {
            "app_environment": _label(settings.app_env),
            "log_level": _label(settings.log_level),
            "max_upload_mb": settings.max_upload_mb,
            "image_concurrency": settings.image_concurrency,
            "image_retries": settings.image_retries,
            "quota_cooldown_s": settings.openai_quota_cooldown_seconds,
            "mock_images": settings.use_mock_images,
            "image_cache": settings.enable_image_cache,
            "kids_menu": settings.menu_kids_enabled,
            "portrait_studio": settings.menu_portrait_studio_enabled,
            "openai_cost_sync_minutes": settings.openai_cost_sync_interval_minutes if settings.openai_cost_sync_enabled else None,
        },
        "ai": {
            "models": {
                "menu_images": _model(settings.openai_image_model),
                "recipes": _model(settings.recipe_model),
                "wish_collage": _model(settings.wallpaper_image_model),
                "voice": _model(settings.openai_tts_model),
                "gift_concept": GIFT_CONCEPT_MODEL,
            },
            "settings": {
                "menu_image_size": _label(settings.openai_image_size),
                "menu_image_quality": _label(settings.openai_image_quality),
                "collage_image_quality": _label(settings.wallpaper_image_quality),
                "voice_name": _label(settings.openai_tts_voice),
                "video_seconds": settings.gift_video_seconds,
            },
        },
        "service_config": {
            "openai": _configured(settings.openai_api_key),
            "openai_cost_import": settings.openai_cost_sync_enabled and _configured(settings.openai_admin_api_key),
            "telegram_bot": bool(settings.bot_token and settings.bot_token != "replace_me"),
            "wayforpay": WayForPayService(settings).ready,
            "wayforpay_test_mode": settings.wayforpay_test_mode,
            "portmone": payment.portmone_ready,
            "portmone_test_mode": settings.portmone_test_mode,
            "monobank": payment.mono_ready,
            "telegram_stars_menu": settings.menu_price_stars > 0,
            "spoonacular": _configured(settings.spoonacular_api_key),
            "smtp": bool(settings.smtp_host and settings.smtp_user and _configured(settings.smtp_password)),
        },
        "runtime": {
            "bot_initialized": getattr(state, "bot", None) is not None,
            "menu_pipeline": diagnostics() if callable(diagnostics) else None,
            "registered_workers": {
                key: getattr(state, key, None) is not None for key in (
                    "factory_storage_monitor", "scheduled_delivery", "openai_cost_sync",
                    "wayforpay_delivery", "video_retention",
                )
            },
        },
    }


async def snapshot(settings: Settings, state, factory) -> dict:
    now = datetime.now(UTC)
    railway = railway_context(os.environ)
    disks, resources, revisions, database, observed = await asyncio.gather(
        asyncio.to_thread(_disk_snapshot, settings, railway["mount_path"]),
        asyncio.to_thread(_resources),
        asyncio.to_thread(_code_revisions),
        _database(factory), _ai_activity(factory, now),
    )
    database["expected_revisions"] = list(revisions)
    return {
        "checked_at": now, "railway": railway, "storage": disks, "resources": resources,
        "database": database, "ai_activity": observed, "ai_sample_limit": SAMPLE_SIZE,
        **_profile(settings, state),
    }
