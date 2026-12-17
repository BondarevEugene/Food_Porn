"""Local campaign plans. This module deliberately has no ad-provider write client."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.crm.models import AdDraft, AdMenuAttribution, AdStart
from app.database.models import Menu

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
    counts = {code: (starts, clicks) for code, starts, clicks in (await session.execute(
        select(AdStart.code, func.count(), func.count(AdStart.clicked_create_at))
        .where(AdStart.code.in_([row.code for row in rows])).group_by(AdStart.code)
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
    await session.commit()
    return result.rowcount == 1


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
