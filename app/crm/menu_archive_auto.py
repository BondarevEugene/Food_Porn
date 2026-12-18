"""Opt-in, bounded periodic archival of already completed print PDFs."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import String, cast, func, select

from app.crm import menu_archive, service, storage_artifacts
from app.database.models import FileKind, GeneratedFile, Menu, MenuStatus
from app.database.repositories import MenuRepository
from app.services.settings_service import get_setting, set_setting

SETTING = "food_archive_auto"
DEFAULT_DAYS = 2
MAX_DAYS = 365
INTERVAL = 15 * 60
BATCH = 5
SCAN = 30
LOCK_ID = 226091841
logger = logging.getLogger(__name__)


async def policy(session) -> tuple[bool, int]:
    try:
        data = json.loads(await get_setting(session, SETTING, "{}"))
        days = data["days"]
        if type(days) is int and 1 <= days <= MAX_DAYS and type(data["enabled"]) is bool:
            return data["enabled"], days
    except (ValueError, KeyError, TypeError):
        pass
    return False, DEFAULT_DAYS


async def save_policy(session, enabled: bool, days: int) -> None:
    await set_setting(session, SETTING, json.dumps({"enabled": enabled, "days": days}))


def candidates(cutoff, after: int):
    artifact = storage_artifacts.artifacts.c
    registered = select(artifact.id).where(
        artifact.bot_id == "food_porn",
        artifact.connection == menu_archive.CONNECTION,
        artifact.bucket == menu_archive.BUCKET,
        artifact.order_type == "menu",
        artifact.order_id == cast(Menu.id, String),
        artifact.kind == "print_pdf",
        artifact.state == "protected",
        artifact.retention_hold.is_(True),
        artifact.registered_at >= Menu.updated_at,
        artifact.registered_at >= GeneratedFile.updated_at,
    ).correlate(Menu, GeneratedFile).exists()
    return (
        select(Menu.id)
        .join(GeneratedFile, GeneratedFile.menu_id == Menu.id)
        .where(
            Menu.id > after, Menu.status == MenuStatus.COMPLETED,
            Menu.is_paid.is_(True), Menu.processing_token.is_(None),
            Menu.updated_at <= cutoff,
            GeneratedFile.kind == FileKind.PRINT_PDF, GeneratedFile.updated_at <= cutoff,
            ~registered,
        )
        .distinct().order_by(Menu.id).limit(SCAN)
    )


def _timestamp(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _eligible_path(menu, root, cutoff):
    if menu is None or _timestamp(menu.updated_at) > cutoff:
        raise menu_archive.ArchiveUnavailable("The menu has not rested long enough.")
    path = menu_archive.menu_pdf_path(menu, root)
    pdf = next(file for file in menu.files if file.kind == FileKind.PRINT_PDF)
    if _timestamp(pdf.updated_at) > cutoff:
        raise menu_archive.ArchiveUnavailable("The PDF was updated recently.")
    return path


async def run_batch(sessions, root, after=0, *, now=None) -> int:
    if not menu_archive.configured():
        return 0
    now = now or datetime.now(UTC)
    # Serialize periodic workers across Railway replicas. The row-level
    # registration and immutable R2 object key also protect concurrent manual copies.
    async with sessions() as lock:
        if lock.get_bind().dialect.name == "postgresql" and not await lock.scalar(
            select(func.pg_try_advisory_xact_lock(LOCK_ID))
        ):
            return after
        enabled, days = await policy(lock)
        if not enabled:
            return 0
        ids = (await lock.scalars(candidates(now - timedelta(days=days), after))).all()
        attempts = 0
        for menu_id in ids:
            async with sessions() as session:
                enabled, days = await policy(session)
                if not enabled:
                    return 0
                cutoff = now - timedelta(days=days)
                menu = await MenuRepository(session).get(menu_id, full=True)
                try:
                    path = _eligible_path(menu, root, cutoff)
                except menu_archive.ArchiveUnavailable:
                    after = menu_id
                    continue
            attempts += 1
            try:
                receipt = await asyncio.to_thread(menu_archive.archive_copy, root, path)
                async with sessions() as session:
                    menu = await MenuRepository(session).get(menu_id, full=True, for_update=True)
                    if _eligible_path(menu, root, cutoff) != path:
                        raise menu_archive.ArchiveUnavailable("The canonical path changed.")
                    await storage_artifacts.register(
                        session, bot_id="food_porn", connection=menu_archive.CONNECTION,
                        bucket=menu_archive.BUCKET, object_key=receipt.key, order_type="menu",
                        order_id=str(menu_id), kind="print_pdf", bytes_count=receipt.size, etag=receipt.etag,
                    )
                    service.audit(session, "system:menu-archive", "storage.menu.archive_auto_verified", {
                        "menu_id": menu_id, "bytes": receipt.size,
                    })
                    await session.commit()
            except menu_archive.ArchiveUnavailable as exc:
                logger.warning("Automatic menu archive skipped: %s", type(exc).__name__)
            except Exception as exc:
                # Back off on a provider/database outage rather than hitting it once per order.
                logger.warning("Automatic menu archive unavailable: %s", type(exc).__name__)
                return after
            after = menu_id
            if attempts >= BATCH:
                return after
        return after if len(ids) == SCAN else 0


async def _run(sessions, root):
    from app.crm import menu_archive_evict

    cursor = eviction_cursor = 0
    while True:
        await asyncio.sleep(INTERVAL)
        try:
            cursor = await run_batch(sessions, root, cursor)
            eviction_cursor = await menu_archive_evict.run_batch(sessions, root, eviction_cursor)
        except Exception as exc:
            logger.warning("Automatic menu archive worker: %s", type(exc).__name__)


@asynccontextmanager
async def worker(sessions, root):
    task = asyncio.create_task(_run(sessions, root)) if menu_archive.configured() else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
