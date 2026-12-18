"""Remove only an opted-in, canonical menu PDF whose current R2 copy was read back."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import String, cast, func, select

from app.crm import (
    local_storage,
    menu_archive,
    menu_archive_auto,
    menu_archive_read,
    service,
    storage_artifacts,
)
from app.database.models import AppSetting, FileKind, GeneratedFile, Menu, MenuStatus
from app.database.repositories import MenuRepository
from app.services.menu_delivery import MenuDeliveryUnavailable, paid_menu_document
from app.services.settings_service import get_setting, set_setting

SETTING = "food_archive_release_disk_since"
LOCK_ID = 226091842
SCAN = 20
BATCH = 4
logger = logging.getLogger(__name__)


def _start(value: str | None) -> datetime | None:
    try:
        since = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return since if since.tzinfo else None


async def opt_in_since(session) -> datetime | None:
    return _start(await get_setting(session, SETTING))


async def set_opt_in(session, enabled: bool) -> None:
    since = await opt_in_since(session)
    await set_setting(session, SETTING, (since or datetime.now(UTC)).isoformat() if enabled else "")


def _candidates(since, cutoff, after):
    artifact = storage_artifacts.artifacts.c
    return (
        select(Menu.id).join(GeneratedFile, GeneratedFile.menu_id == Menu.id).where(
            Menu.id > after, Menu.created_at >= since, Menu.updated_at <= cutoff,
            Menu.status == MenuStatus.COMPLETED, Menu.is_paid.is_(True),
            Menu.processing_token.is_(None),
            GeneratedFile.kind == FileKind.PRINT_PDF, GeneratedFile.updated_at <= cutoff,
            select(artifact.id).where(
                artifact.bot_id == "food_porn", artifact.connection == menu_archive.CONNECTION,
                artifact.bucket == menu_archive.BUCKET, artifact.order_type == "menu",
                artifact.order_id == cast(Menu.id, String), artifact.kind == "print_pdf",
                artifact.state == "protected", artifact.retention_hold.is_(True),
                artifact.registered_at >= GeneratedFile.updated_at,
            ).correlate(Menu, GeneratedFile).exists(),
        ).distinct().order_by(Menu.id).limit(SCAN)
    )


def _verified_local_version(root, path, payload):
    local, revision = menu_archive.read_managed_version(root, path)
    if local != payload:
        raise menu_archive.ArchiveUnavailable("Local PDF does not match the archived version")
    return revision


async def _remove_one(sessions, root, menu_id, since, now, cutoff):
    async with sessions() as session:
        menu = await MenuRepository(session).get(menu_id, full=True)
        path = menu_archive_auto._eligible_path(menu, root, cutoff)
        if not (root / path).is_file():
            return False
        paid_menu_document(menu, FileKind.RECIPE_SHEET)
        record = await menu_archive_read.find_pdf(session, menu, root)
        if record is None:
            return False
    payload = await record.read()
    revision = await asyncio.to_thread(_verified_local_version, root, path, payload)
    async with sessions() as session:
        current_since = _start(await session.scalar(
            select(AppSetting.value).where(AppSetting.key == SETTING).with_for_update()
        ))
        enabled, days = await menu_archive_auto.policy(session)
        if current_since != since or not enabled:
            return False
        menu = await MenuRepository(session).get(menu_id, full=True, for_update=True)
        if (menu_archive_auto._eligible_path(menu, root, now - timedelta(days=days)) != path
                or menu_archive_auto._timestamp(menu.created_at) < since):
            return False
        paid_menu_document(menu, FileKind.RECIPE_SHEET)
        if await menu_archive_read.find_pdf(session, menu, root) != record:
            return False
        # Registration is already committed. A file changed or replaced during verification
        # fails the version check; no order, archive or database file is removed.
        released = local_storage.delete_print_pdf(root, path, revision)
        service.audit(session, "system:menu-archive", "storage.menu.local_released", {
            "menu_id": menu_id, "bytes": released,
        })
        await session.commit()
    return True


async def run_batch(sessions, root, after=0, *, now=None) -> int:
    if not menu_archive.configured() or not local_storage.supports_delete():
        return 0
    now = now or datetime.now(UTC)
    async with sessions() as lock:
        if lock.get_bind().dialect.name == "postgresql" and not await lock.scalar(
            select(func.pg_try_advisory_xact_lock(LOCK_ID))
        ):
            return after
        since = await opt_in_since(lock)
        enabled, days = await menu_archive_auto.policy(lock)
        if not since or not enabled:
            return 0
        cutoff = now - timedelta(days=days)
        ids = (await lock.scalars(_candidates(since, cutoff, after))).all()
        attempted = 0
        for menu_id in ids:
            after = menu_id
            try:
                if await _remove_one(sessions, root, menu_id, since, now, cutoff):
                    attempted += 1
            except (MenuDeliveryUnavailable, menu_archive.ArchiveUnavailable, OSError) as exc:
                attempted += 1
                logger.warning("Menu archive retained local PDF %s: %s", menu_id, type(exc).__name__)
            if attempted >= BATCH:
                return after
        return after if len(ids) == SCAN else 0
