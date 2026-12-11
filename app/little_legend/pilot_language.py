"""Explicit Telegram language preference for the Little Legend pilot."""
from __future__ import annotations

from typing import Literal

from sqlalchemy import BigInteger, Column, MetaData, String, Table, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database.session import async_session_maker

PilotLanguage = Literal["ru", "uk", "en"]
metadata = MetaData()
preferences = Table(
    "little_legend_pilot_languages", metadata,
    Column("owner_id", BigInteger, primary_key=True),
    Column("language", String(2), nullable=False),
)


async def read_pilot_language(session, owner_id: int) -> PilotLanguage:
    value = await session.scalar(select(preferences.c.language).where(preferences.c.owner_id == owner_id))
    return value if value in {"ru", "uk", "en"} else "ru"


async def load_pilot_language(owner_id: int) -> PilotLanguage:
    async with async_session_maker() as session:
        return await read_pilot_language(session, owner_id)


async def save_pilot_language(session, owner_id: int, language: PilotLanguage) -> None:
    if owner_id <= 0 or language not in {"ru", "uk", "en"}:
        raise ValueError("Unsupported pilot language")
    statement = pg_insert(preferences).values(owner_id=owner_id, language=language)
    await session.execute(statement.on_conflict_do_update(
        index_elements=["owner_id"], set_={"language": statement.excluded.language},
    ))
