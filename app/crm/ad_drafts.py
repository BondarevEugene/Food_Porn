"""Local campaign plans. This module deliberately has no ad-provider write client."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.config import Settings
from app.crm.models import AdDraft, AdStart

Product = Literal["menu", "kids_menu", "gift", "video", "little_legend"]
Channel = Literal["instagram", "facebook", "telegram", "google", "other"]
CODE = re.compile(r"[A-Za-z0-9_-]{16}")
MAX_DRAFTS = 100


def public_draft(draft: AdDraft, username: str | None, starts: int = 0) -> dict:
    link = f"https://t.me/{username}?start=adv_{draft.code}" if username and not draft.archived else None
    return {
        "code": draft.code, "title": draft.title, "product": draft.product, "channel": draft.channel,
        "audience": draft.audience, "note": draft.note, "archived": draft.archived,
        "budget_uah": str(draft.budget_uah) if draft.budget_uah is not None else None,
        "created_at": draft.created_at, "unique_starts": starts, "link": link,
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
    counts = dict((await session.execute(
        select(AdStart.code, func.count()).where(AdStart.code.in_([row.code for row in rows]))
        .group_by(AdStart.code)
    )).all())
    return [public_draft(row, username, counts.get(row.code, 0)) for row in rows]


async def record_start(session, code: str, telegram_id: int, settings: Settings) -> bool:
    """Store no raw user identifier and count one start per person per link."""
    if not CODE.fullmatch(code) or telegram_id <= 0:
        return False
    secret = settings.channel_link_secret.get_secret_value() or settings.bot_token
    if not secret or secret == "replace_me":
        return False
    digest = hmac.new(secret.encode(), f"ad-start:v1:{code}:{telegram_id}".encode(), hashlib.sha256).hexdigest()
    dialect = session.get_bind().dialect.name
    if dialect not in {"postgresql", "sqlite"}:
        return False
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    # Insert from an active draft in one statement. The unique composite key
    # also deduplicates concurrent updates and Telegram retries.
    query = insert(AdStart).from_select(
        ["code", "visitor_hash", "created_at"],
        select(AdDraft.code, literal(digest), literal(datetime.now(UTC), type_=AdStart.created_at.type))
        .where(AdDraft.code == code, AdDraft.archived.is_(False)),
    ).on_conflict_do_nothing(index_elements=["code", "visitor_hash"])
    result = await session.execute(query)
    await session.commit()
    return result.rowcount == 1
