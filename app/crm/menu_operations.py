"""Owner-only diagnostics and recovery for the existing Telegram menu order."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.crm.menu_archive_read import ArchivedPDF, find_pdf
from app.crm.models import Audit
from app.crm.service import CASH_PROVIDERS, FREE_PROVIDERS
from app.database.models import FileKind, GenerationStatus, Menu, MenuStatus, WayForPayPayment
from app.services.kids_menu import THEMES, kids_photo_fields_empty, kids_text, kids_theme
from app.services.menu_delivery import (
    MenuDeliveryUnavailable,
    paid_menu_document,
    paid_menu_documents,
)
from app.services.menu_portrait_guard import (
    MenuPortraitUnavailable,
    rejected_portrait_role,
    require_menu_scene,
    require_menu_scene_consent,
)
from app.services.menu_recipe_cache import cached_recipe_details

ACTION_COOLDOWN = timedelta(minutes=2)
RETRY = "menu.operations.retry"
RESEND_REQUEST = "menu.operations.resend_requested"
RESEND_CONFIRMED = "menu.operations.resend_confirmed"


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _recent(value: datetime | None, now: datetime) -> bool:
    value = _aware(value)
    return bool(value and value > now - ACTION_COOLDOWN)


def _file_exists(path: str | None) -> bool:
    try:
        return bool(path and Path(path).is_file())
    except (OSError, ValueError):
        return False


def _managed_document(path: str | None, order_id: int, settings: Settings) -> Path | None:
    if not path:
        return None
    expected = settings.generated_dir.resolve() / str(order_id)
    try:
        candidate = Path(path)
        resolved = candidate.resolve(strict=True)
        if not candidate.is_symlink() and resolved.parent == expected and resolved.is_file():
            return resolved
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _saved_documents(menu: Menu, candidates: tuple[Path | None, Path | None]) -> tuple[Path, Path] | None:
    booklet, recipes = candidates
    if booklet is None or recipes is None:
        return None
    try:
        if booklet.samefile(recipes):
            return None
        return paid_menu_documents(menu)
    except (MenuDeliveryUnavailable, OSError):
        return None


async def _action_time(session: AsyncSession, order_id: int, action: str) -> datetime | None:
    return _aware(await session.scalar(
        select(Audit.created_at)
        .where(Audit.action == action, Audit.details["menu_id"].as_integer() == order_id)
        .order_by(Audit.created_at.desc())
        .limit(1)
    ))


async def _payment_attempt(session: AsyncSession, menu: Menu) -> WayForPayPayment | None:
    if menu.payment_system != "wayforpay" or not menu.payment_id:
        return None
    return await session.scalar(
        select(WayForPayPayment).where(
            WayForPayPayment.order_reference == menu.payment_id,
            WayForPayPayment.product == "menu",
            WayForPayPayment.reference_id == str(menu.id),
            WayForPayPayment.telegram_user_id == menu.customer.telegram_user_id,
            WayForPayPayment.grants_entitlement.is_(True),
            WayForPayPayment.test_mode.is_(False),
            WayForPayPayment.status == "approved",
        )
    )


def _payment_kind(menu: Menu) -> str:
    if not menu.is_paid:
        return "unpaid"
    if menu.payment_system in FREE_PROVIDERS:
        return "vip"
    if menu.payment_system == "telegram_stars":
        return "stars"
    return "cash" if menu.payment_system in CASH_PROVIDERS else "unclassified"


def _next_incomplete_stage(menu: Menu, images_done: int, recipes_done: int, total: int) -> str:
    if rejected_portrait_role(menu):
        return "replace_photo"
    if not total or (
        not kids_photo_fields_empty(menu) if kids_theme(menu)
        else not (menu.cover_photo_path and menu.spread_photo_path)
    ):
        return "inputs"
    if images_done < total:
        return "images"
    if recipes_done < total:
        return "recipes"
    return "assembly_or_delivery"


async def inspect_order(
    session: AsyncSession, menu: Menu, settings: Settings,
) -> tuple[dict, tuple[Path | ArchivedPDF, Path] | None]:
    now = datetime.now(UTC)
    lease_until = _aware(menu.processing_lease_until)
    active = bool(lease_until and lease_until > now)
    retry_at = await _action_time(session, menu.id, RETRY)
    resend_at = await _action_time(session, menu.id, RESEND_REQUEST)
    resend_confirmed_at = await _action_time(session, menu.id, RESEND_CONFIRMED)
    production = menu.status
    files = {row.kind: row.path for row in menu.files}
    booklet = _managed_document(files.get(FileKind.PRINT_PDF), menu.id, settings)
    recipes = _managed_document(files.get(FileKind.RECIPE_SHEET), menu.id, settings)
    booklet_available, recipes_available = booklet is not None, recipes is not None
    telegram = menu.source_channel == "telegram" and menu.customer.telegram_user_id > 0
    documents = _saved_documents(menu, (booklet, recipes)) if telegram and menu.is_paid else None

    if not booklet_available and telegram and menu.is_paid and recipes_available:
        archive = await find_pdf(session, menu, settings.storage_root)
        if archive:
            try:
                paid_menu_document(menu, FileKind.RECIPE_SHEET)
            except MenuDeliveryUnavailable:
                pass
            else:
                documents = (archive, recipes)
                booklet_available = True

    items = [item for item in menu.items if item.title != "—"]
    total = len(items)
    images_done = sum(
        item.generation_status == GenerationStatus.DONE and _file_exists(item.image_path)
        for item in items
    )
    recipes_done = sum(cached_recipe_details(item) is not None for item in items)
    incomplete = production in (MenuStatus.FAILED, MenuStatus.PARTIAL_SUCCESS)
    # A fresh queue entry is allowed time to acquire its lease.
    stalled = production == MenuStatus.QUEUED and not active and not _recent(menu.updated_at, now)
    next_stage = _next_incomplete_stage(menu, images_done, recipes_done, total)
    stage = ("ready" if booklet_available and recipes_available and not active else
             next_stage if incomplete or stalled else "processing" if active else "unknown")

    wayforpay = await _payment_attempt(session, menu)
    auto_pending = bool(wayforpay and wayforpay.delivery_due_at and not wayforpay.delivery_sent_at)
    delivery_confirmed = max(filter(None, (
        resend_confirmed_at,
        _aware(wayforpay.delivery_sent_at) if wayforpay else None,
    )), default=None)
    latest_send_uncertain = bool(resend_at and (
        not resend_confirmed_at or resend_at > resend_confirmed_at
    ))
    delivery = (
        "not_telegram" if not telegram else
        "check_telegram" if latest_send_uncertain else
        "sent" if delivery_confirmed else
        "awaiting_payment" if not menu.is_paid else
        "scheduled" if auto_pending else
        "unverified" if documents or production == MenuStatus.COMPLETED else
        "not_ready"
    )

    payment_kind = _payment_kind(menu)
    entitled = menu.is_paid and (
        menu.payment_system != "wayforpay" or wayforpay is not None
    )
    # Never run the pipeline for a possibly refunded/partially confirmed order.
    has_checkout = bool(menu.payment_id or menu.paid_at or menu.payment_system)
    if not entitled and not has_checkout:
        has_checkout = bool(await session.scalar(
            select(WayForPayPayment.id).where(
                WayForPayPayment.product == "menu",
                WayForPayPayment.reference_id == str(menu.id),
                WayForPayPayment.telegram_user_id == menu.customer.telegram_user_id,
                WayForPayPayment.grants_entitlement.is_(True),
            ).limit(1),
        ))

    portraits_allowed = True
    try:
        require_menu_scene(settings, menu)
        require_menu_scene_consent(menu)
    except MenuPortraitUnavailable:
        portraits_allowed = False

    busy = active or _recent(retry_at, now) or _recent(resend_at, now)
    can_retry = (
        telegram and (incomplete or stalled) and not documents and not busy
        and next_stage not in {"replace_photo", "inputs"} and portraits_allowed
        and (entitled or not menu.is_paid and not has_checkout)
        and not auto_pending and not delivery_confirmed
    )
    can_resend = bool(
        entitled and documents and not busy and not auto_pending
        and production in (MenuStatus.PAID, MenuStatus.COMPLETED, MenuStatus.PARTIAL_SUCCESS, MenuStatus.FAILED)
    )

    return {
        "id": menu.id,
        "format": getattr(menu, "output_format", None) or "a3",
        "kids_world": (
            kids_text("ru", THEMES[theme][0]) if (theme := kids_theme(menu)) in THEMES else None
        ),
        "payment": {
            "kind": payment_kind,
            "provider": menu.payment_system,
            "amount_uah": str(menu.price_amount) if menu.price_amount is not None else None,
            "stars": menu.stars_amount,
            "paid_at": menu.paid_at,
        },
        "production": {
            "status": production, "stage": stage, "active": active, "stalled": stalled,
            "images_done": images_done, "recipes_done": recipes_done, "items": total,
            "needs_photo": next_stage == "replace_photo",
            "portraits_allowed": portraits_allowed,
        },
        "delivery": {
            "status": delivery, "confirmed_at": delivery_confirmed,
            "booklet": booklet_available, "recipes": recipes_available,
        },
        "actions": {"retry": can_retry, "resend": can_resend},
    }, documents
