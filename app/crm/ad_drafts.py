"""Local campaign plans. This module deliberately has no ad-provider write client."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import String, and_, cast, func, literal, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.crm.models import (
    AdCollageAttribution,
    AdDraft,
    AdGiftAttribution,
    AdMenuAttribution,
    AdStart,
    GiftPaymentReceipt,
    GiftPurchase,
)
from app.database.models import Menu, WallpaperOrder, WayForPayPayment

Product = Literal["menu", "kids_menu", "gift", "video", "little_legend"]
Channel = Literal["instagram", "facebook", "telegram", "google", "other"]
CODE = re.compile(r"[A-Za-z0-9_-]{16}")
MAX_DRAFTS = 100
ATTRIBUTION_WINDOW = timedelta(days=7)
logger = logging.getLogger(__name__)


def public_draft(
    draft: AdDraft, username: str | None, starts: int = 0, orders: int = 0, paid: int = 0,
    *, create_clicks: int = 0,
) -> dict:
    link = f"https://t.me/{username}?start=adv_{draft.code}" if username and not draft.archived else None
    return {
        "code": draft.code, "title": draft.title, "product": draft.product, "channel": draft.channel,
        "audience": draft.audience, "note": draft.note, "archived": draft.archived,
        "budget_uah": str(draft.budget_uah) if draft.budget_uah is not None else None,
        "created_at": draft.created_at, "unique_starts": starts, "unique_create_clicks": create_clicks, "link": link,
        "meta_ad_id": draft.meta_ad_id, "approved_orders": orders, "paid_orders": paid,
    }


async def live_bot_name(state) -> str | None:
    bot = getattr(state, "bot", None)
    if bot is None:
        return None
    try:
        # aiogram caches own identity during polling. On a cold cache this
        # only reads Telegram's bot identity, never sends a message.
        async with asyncio.timeout(2):
            name = (await bot.me()).username
    except Exception:
        return None
    return name if name and re.fullmatch(r"[A-Za-z0-9_]{5,32}", name) else None


async def list_drafts(session, username: str | None) -> list[dict]:
    rows = (await session.scalars(
        select(AdDraft).order_by(AdDraft.archived, AdDraft.created_at.desc()).limit(MAX_DRAFTS)
    )).all()
    if not rows:
        return []
    codes = [row.code for row in rows]
    counts = {code: (starts, clicks) for code, starts, clicks in (await session.execute(
        select(AdStart.code, func.count(), func.count(AdStart.clicked_create_at))
        .where(AdStart.code.in_(codes)).group_by(AdStart.code)
    )).all()}
    orders = {code: (approved, paid) for code, approved, paid in (await session.execute(
        select(
            AdMenuAttribution.code, func.count(),
            func.count().filter(
                Menu.is_paid.is_(True), Menu.paid_at.is_not(None),
                Menu.payment_system.in_(("wayforpay", "telegram_stars")),
            ),
        ).join(Menu, Menu.id == AdMenuAttribution.menu_id)
        .where(AdMenuAttribution.code.in_([row.code for row in rows]))
        .group_by(AdMenuAttribution.code)
    )).all()}
    gift_codes = [row.code for row in rows if row.product in {"gift", "video"}]
    if gift_codes:
        # A receipt must point to an approved, real entitlement-bearing charge,
        # not just a status flag on the quote or a sandbox provider event.
        receipt = GiftPaymentReceipt
        attempt = WayForPayPayment
        purchase = GiftPurchase
        issued = attempt.__table__.alias("gift_invoice")
        has_invoice = select(issued.c.id).where(
            issued.c.product == "gift_purchase", issued.c.reference_id == purchase.id,
            issued.c.telegram_user_id == purchase.telegram_user_id,
            issued.c.test_mode.is_(False), issued.c.grants_entitlement.is_(True),
        ).exists()
        gift_orders = (await session.execute(
            select(AdGiftAttribution.code, func.count(), func.count(attempt.id))
            .join(purchase, purchase.id == AdGiftAttribution.purchase_id)
            .outerjoin(receipt, and_(
                receipt.purchase_id == purchase.id, receipt.provider == "wayforpay",
                receipt.amount == purchase.total_amount, receipt.currency == purchase.currency,
            ))
            .outerjoin(attempt, and_(
                attempt.order_reference == receipt.provider_payment_id,
                attempt.reference_id == purchase.id, attempt.telegram_user_id == purchase.telegram_user_id,
                attempt.product == "gift_purchase", attempt.status == "approved", attempt.paid_at.is_not(None),
                attempt.test_mode.is_(False), attempt.grants_entitlement.is_(True),
                attempt.amount == receipt.amount, attempt.currency == receipt.currency,
            ))
            .where(AdGiftAttribution.code.in_(gift_codes), has_invoice)
            .group_by(AdGiftAttribution.code)
        )).all()
        orders.update({code: (checkouts, paid) for code, checkouts, paid in gift_orders})
        collage = WallpaperOrder
        legacy_attempt = WayForPayPayment
        verified_card = select(legacy_attempt.id).where(
            legacy_attempt.order_reference == collage.payment_id,
            legacy_attempt.reference_id == cast(collage.id, String),
            legacy_attempt.telegram_user_id == collage.telegram_user_id,
            legacy_attempt.product == "wallpaper", legacy_attempt.status == "approved",
            legacy_attempt.paid_at.is_not(None), legacy_attempt.test_mode.is_(False),
            legacy_attempt.grants_entitlement.is_(True),
            legacy_attempt.amount == collage.amount, legacy_attempt.currency == "UAH",
        ).exists()
        verified = and_(
            collage.paid.is_(True), collage.payment_id.is_not(None),
            or_(
                and_(collage.payment_system == "telegram_stars", collage.stars_amount > 0),
                and_(collage.payment_system == "wayforpay", verified_card),
            ),
        )
        legacy_orders = (await session.execute(
            select(AdCollageAttribution.code, func.count(), func.count().filter(verified))
            .join(collage, collage.id == AdCollageAttribution.order_id)
            .where(AdCollageAttribution.code.in_(gift_codes))
            .group_by(AdCollageAttribution.code)
        )).all()
        for code, offered, paid in legacy_orders:
            modern_offered, modern_paid = orders.get(code, (0, 0))
            orders[code] = (modern_offered + offered, modern_paid + paid)
    result = []
    for row in rows:
        starts, clicks = counts.get(row.code, (0, 0))
        result.append(public_draft(row, username, starts, *orders.get(row.code, (0, 0)), create_clicks=clicks))
    return result


def _identity(settings: Settings, namespace: str, telegram_id: int) -> str | None:
    secret = settings.channel_link_secret.get_secret_value() or settings.bot_token
    if not secret or secret == "replace_me" or telegram_id <= 0:
        return None
    return hmac.new(secret.encode(), f"{namespace}:{telegram_id}".encode(), hashlib.sha256).hexdigest()


async def campaign_product(session, code: str) -> str | None:
    """Look up an active destination, independent of visitor counters."""
    if not CODE.fullmatch(code):
        return None
    return await session.scalar(
        select(AdDraft.product).where(AdDraft.code == code, AdDraft.archived.is_(False))
    )


async def record_start(session, code: str, telegram_id: int, settings: Settings) -> bool:
    """Deduplicate link opens, but refresh eligible Instagram attribution on repeat opens."""
    if not CODE.fullmatch(code):
        return False
    digest = _identity(settings, f"ad-start:v1:{code}", telegram_id)
    if digest is None:
        return False
    dialect = session.get_bind().dialect.name
    if dialect not in {"postgresql", "sqlite"}:
        return False
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    now = datetime.now(UTC)
    query = insert(AdStart).from_select(
        ["code", "visitor_hash", "created_at"],
        select(AdDraft.code, literal(digest), literal(now, type_=AdStart.created_at.type))
        .where(AdDraft.code == code, AdDraft.archived.is_(False)),
    ).on_conflict_do_nothing(index_elements=["code", "visitor_hash"])
    result = await session.execute(query)
    # The separate visitor key is populated only for Instagram menu links,
    # and is never returned to the CRM client or sent to Meta.
    await session.execute(
        update(AdStart).where(
            AdStart.code == code, AdStart.visitor_hash == digest,
            AdStart.code.in_(select(AdDraft.code).where(
                AdDraft.code == code, AdDraft.archived.is_(False),
                AdDraft.channel == "instagram", AdDraft.product.in_(("menu", "kids_menu")),
            )),
        ).values(lookup_hash=_identity(settings, "ig-menu:v1", telegram_id), last_started_at=now)
    )
    await session.commit()
    return result.rowcount == 1


async def record_create_click(session, code: str, product: str, telegram_id: int, settings: Settings) -> bool:
    """Stamp only this visitor's existing start, once per active campaign."""
    if not CODE.fullmatch(code):
        return False
    digest = _identity(settings, f"ad-start:v1:{code}", telegram_id)
    if digest is None:
        return False
    active = select(AdDraft.code).where(
        AdDraft.code == code, AdDraft.archived.is_(False), AdDraft.product == product,
    )
    result = await session.execute(
        update(AdStart).where(
            AdStart.code == code, AdStart.visitor_hash == digest, AdStart.clicked_create_at.is_(None),
            AdStart.code.in_(active),
        ).values(clicked_create_at=datetime.now(UTC))
    )
    if product in {"gift", "video"}:
        # Refresh the source on a repeated click but never increase the unique
        # click counter. The separate gift namespace won't affect menu reports.
        await session.execute(
            update(AdStart).where(
                AdStart.code == code, AdStart.visitor_hash == digest, AdStart.code.in_(active),
            ).values(lookup_hash=_identity(settings, "gift-ad:v1", telegram_id), last_gift_clicked_at=datetime.now(UTC))
        )
    await session.commit()
    return result.rowcount == 1


def _gift_source(lookup: str, products: tuple[str, ...]):
    now = datetime.now(UTC)
    return select(AdStart.code).join(AdDraft, AdDraft.code == AdStart.code).where(
        AdStart.lookup_hash == lookup, AdStart.last_gift_clicked_at > now - ATTRIBUTION_WINDOW,
        AdStart.last_gift_clicked_at <= now, AdDraft.archived.is_(False), AdDraft.product.in_(products),
    ).order_by(AdStart.last_gift_clicked_at.desc(), AdStart.code).limit(1)


async def attribute_collage_for_payment(factory, order: WallpaperOrder, settings: Settings) -> None:
    """Snapshot the source of a regular payable collage, before showing payment options."""
    lookup = _identity(settings, "gift-ad:v1", order.telegram_user_id)
    if lookup is None or order.paid or order.amount <= 0:
        return
    try:
        async with asyncio.timeout(2), factory() as session:
            dialect = session.get_bind().dialect.name
            if dialect not in {"postgresql", "sqlite"}:
                return
            insert = pg_insert if dialect == "postgresql" else sqlite_insert
            selected = _gift_source(lookup, ("gift",)).subquery()
            # An organic purchase yields no attribution row.
            source = select(literal(order.id), selected.c.code).where(true())
            await session.execute(insert(AdCollageAttribution).from_select(
                ["order_id", "code"], source,
            ).on_conflict_do_nothing(index_elements=["order_id"]))
            await session.commit()
    except (SQLAlchemyError, TimeoutError):
        logger.warning("Collage campaign attribution unavailable")


async def attribute_gift_checkout(session, purchase: GiftPurchase, settings: Settings) -> None:
    """Freeze one matching campaign at the first live invoice; never change billing."""
    lookup = _identity(settings, "gift-ad:v1", purchase.telegram_user_id)
    products = {"collage": ("gift",), "video": ("video",), "both": ("gift", "video")}.get(purchase.product_choice)
    if lookup is None or not products or settings.wayforpay_test_mode:
        return
    dialect = session.get_bind().dialect.name
    if dialect not in {"postgresql", "sqlite"}:
        return
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    try:
        async with session.begin_nested():
            already_issued = select(WayForPayPayment.id).where(
                WayForPayPayment.product == "gift_purchase", WayForPayPayment.reference_id == purchase.id,
                WayForPayPayment.test_mode.is_(False),
            ).exists()
            selected = _gift_source(lookup, products).where(~already_issued).subquery()
            source = select(literal(purchase.id), selected.c.code).where(true())
            await session.execute(insert(AdGiftAttribution).from_select(
                ["purchase_id", "code"], source,
            ).on_conflict_do_nothing(index_elements=["purchase_id"]))
    except SQLAlchemyError:
        logger.warning("Gift campaign attribution unavailable")


async def attribute_approved_menu(
    session, *, menu_id: int, telegram_id: int, product: str, settings: Settings,
) -> None:
    """Snapshot the most recent matching Instagram link at first approval."""
    lookup = _identity(settings, "ig-menu:v1", telegram_id)
    if lookup is None:
        return
    try:
        # Analytics must not block a real order if its migration or lookup fails.
        async with session.begin_nested():
            now = datetime.now(UTC)
            code = await session.scalar(
                select(AdStart.code).join(AdDraft, AdDraft.code == AdStart.code).where(
                    AdStart.lookup_hash == lookup, AdStart.last_started_at > now - ATTRIBUTION_WINDOW,
                    AdStart.last_started_at <= now, AdDraft.channel == "instagram",
                    AdDraft.product == product, AdDraft.archived.is_(False),
                ).order_by(AdStart.last_started_at.desc(), AdStart.code).limit(1)
            )
            if code and not await session.get(AdMenuAttribution, menu_id):
                session.add(AdMenuAttribution(menu_id=menu_id, code=code, approved_at=now))
    except SQLAlchemyError:
        logger.warning("Instagram menu attribution unavailable")
