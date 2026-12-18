"""Authenticated callers may read one exact private archive copy without local writes."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from app.crm import menu_archive, storage_artifacts
from app.database.models import FileKind

logger = logging.getLogger(__name__)
_read_slots = threading.BoundedSemaphore(2)


@dataclass(frozen=True)
class ArchivedPDF:
    name: str
    key: str
    digest: str
    size: int
    etag: str

    async def read(self) -> bytes:
        return await read_pdf(self)


async def find_pdf(session, menu, root: Path) -> ArchivedPDF | None:
    if not menu_archive.configured():
        return None
    try:
        relative = menu_archive.menu_pdf_path(menu, root, for_read=True)
    except menu_archive.ArchiveUnavailable:
        return None
    name = Path(relative).name
    prefix = f"food-porn/menu/v1/{menu.id}/"
    pdf = next(file for file in menu.files if file.kind == FileKind.PRINT_PDF)
    table = storage_artifacts.artifacts
    rows = (await session.execute(
        select(table.c.object_key, table.c.bytes, table.c.etag).where(
            table.c.bot_id == "food_porn",
            table.c.connection == menu_archive.CONNECTION,
            table.c.bucket == menu_archive.BUCKET,
            table.c.order_type == "menu",
            table.c.order_id == str(menu.id),
            table.c.kind == "print_pdf",
            table.c.state == "protected",
            table.c.retention_hold.is_(True),
            table.c.registered_at >= pdf.updated_at,
        ).limit(2),
    )).all()
    # Never guess which version is current when multiple records match.
    if len(rows) != 1:
        return None
    key, size, etag = rows[0]
    match = re.fullmatch(re.escape(prefix) + r"([a-f0-9]{64})/" + re.escape(name), key)
    if not match or not 1024 <= size <= menu_archive.MAX_BYTES or not etag:
        return None
    return ArchivedPDF(name, key, match[1], size, etag)


def _read(record: ArchivedPDF) -> bytes:
    if not _read_slots.acquire(blocking=False):
        raise menu_archive.ArchiveUnavailable("Archive is busy")
    try:
        response = menu_archive._client().get_object(Bucket=menu_archive.BUCKET, Key=record.key)
        body = response["Body"]
        data = bytearray()
        try:
            if response.get("ContentLength") != record.size or response.get("ETag", "").strip('"') != record.etag:
                raise menu_archive.ArchiveUnavailable("Unexpected archive metadata")
            for chunk in body.iter_chunks(chunk_size=1024 * 1024):
                if len(data) + len(chunk) > record.size:
                    raise menu_archive.ArchiveUnavailable("Archive exceeds expected size")
                data.extend(chunk)
        finally:
            body.close()
        if len(data) != record.size or not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != record.digest:
            raise menu_archive.ArchiveUnavailable("Archive integrity check failed")
        return bytes(data)
    finally:
        _read_slots.release()


async def read_pdf(record: ArchivedPDF) -> bytes:
    try:
        return await asyncio.to_thread(_read, record)
    except Exception as exc:
        logger.warning("Archived PDF read failed: %s", type(exc).__name__)
        raise menu_archive.ArchiveUnavailable("Копия PDF в архиве временно недоступна.") from None
