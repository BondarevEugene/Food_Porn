"""Best-effort anonymous Telegram interaction counters; never block the customer flow."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.crm.models import DailyQualitySignal

logger = logging.getLogger(__name__)
EVENTS = ("start", "menu_click", "gift_click", "book_click")
CALLBACKS = {"prod_food_porn": "menu_click", "prod_manifestation": "gift_click",
             "prod_little_legend": "book_click"}
KYIV = ZoneInfo("Europe/Kyiv")


def signal(event):
    if isinstance(event, Message) and event.chat.type == "private" and event.from_user is not None:
        if re.match(r"^/start(?:@[A-Za-z0-9_]+)?(?:\s|$)", event.text or ""):
            return "start"
    if isinstance(event, CallbackQuery) and event.message is not None and event.message.chat.type == "private":
        return CALLBACKS.get(event.data)
    return None


async def record(factory, name, day):
    if name not in EVENTS:
        raise ValueError("Unknown signal")
    async with factory() as session:
        table = DailyQualitySignal.__table__
        dialect = session.get_bind().dialect.name
        insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}.get(dialect)
        if insert is None:
            return
        await session.execute(insert(table).values(day=day, event=name, count=1).on_conflict_do_update(
            index_elements=[table.c.day, table.c.event], set_={"count": table.c.count + 1},
        ))
        await session.commit()


class QualitySignals(BaseMiddleware):
    def __init__(self, factory):
        self.factory = factory

    async def __call__(self, handler, event, data):
        if name := signal(event):
            try:
                await asyncio.wait_for(record(self.factory, name, datetime.now(UTC).astimezone(KYIV).date()), timeout=.25)
            except Exception:
                # No request content or identity in logs. Never decline a bot action
                # because telemetry failed; these counters are lower bounds.
                logger.warning("Quality signal unavailable")
        return await handler(event, data)
