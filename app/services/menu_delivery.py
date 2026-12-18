"""Resolve already generated paid-menu files without invoking AI or billing."""

from pathlib import Path

from aiogram.types import BufferedInputFile, FSInputFile, InputFile

from app.crm.menu_archive_read import ArchivedPDF, find_pdf
from app.database.models import FileKind, Menu


class MenuDeliveryUnavailable(ValueError):
    """The paid order has no complete, readable delivery package."""


def paid_menu_document(menu: Menu, kind: FileKind) -> Path:
    """Resolve a single existing PDF without regeneration or billing."""
    if not menu.is_paid:
        raise MenuDeliveryUnavailable("Order is not paid")
    if kind not in (FileKind.PRINT_PDF, FileKind.RECIPE_SHEET):
        raise MenuDeliveryUnavailable("Unsupported document")
    by_kind = {file.kind: Path(file.path) for file in menu.files}
    path = by_kind.get(kind)
    if path is None or not path.is_file():
        raise MenuDeliveryUnavailable(f"Generated document missing: {kind.value}")
    try:
        if path.stat().st_size < 1024:
            raise MenuDeliveryUnavailable(f"Generated document is empty: {kind.value}")
        with path.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise MenuDeliveryUnavailable(f"Invalid PDF document: {kind.value}")
    except OSError as exc:
        raise MenuDeliveryUnavailable(f"Generated document unreadable: {kind.value}") from exc
    return path


def paid_menu_documents(menu: Menu) -> tuple[Path, Path]:
    """Return existing print PDF and recipe PDF, or reject incomplete orders."""
    return (
        paid_menu_document(menu, FileKind.PRINT_PDF),
        paid_menu_document(menu, FileKind.RECIPE_SHEET),
    )


async def saved_menu_document(session, menu: Menu, kind: FileKind, root: Path) -> Path | ArchivedPDF:
    """Resolve the current paid local document or its registered private archive version."""
    try:
        return paid_menu_document(menu, kind)
    except MenuDeliveryUnavailable:
        if kind != FileKind.PRINT_PDF:
            raise
        record = await find_pdf(session, menu, root)
        if record is None:
            raise
        return record


async def telegram_document(document: Path | ArchivedPDF) -> InputFile:
    if isinstance(document, Path):
        return FSInputFile(document)
    return BufferedInputFile(await document.read(), filename=document.name)
