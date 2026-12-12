"""Durable intake for the two Little Legend Telegram paths."""
from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    MetaData,
    String,
    Table,
    Text,
    cast,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.little_legend.classic_sources import TALES
from app.little_legend.client_sketch import ParentSketch, outline_from_sketch
from app.little_legend.hero_secret import HeroSecret
from app.little_legend.router import StoryDraft
from app.little_legend.story_modes import (
    ClassicSource,
    SimpleBrief,
    StoryEntry,
    StoryMode,
)

metadata = MetaData()
intakes = Table(
    "little_legend_pilot_intakes", metadata,
    Column("owner_id", BigInteger, primary_key=True),
    Column("flow_key", String(20), nullable=False),
    Column("payload", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

saved_intakes = Table(
    "little_legend_pilot_saved_intakes", metadata,
    Column("owner_id", BigInteger, primary_key=True),
    Column("flow_key", String(20), primary_key=True),
    Column("payload", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

CATALOG = {
    "hare": (
        ("Заєць і черепаха", "Заяц и черепаха", "The Hare and the Tortoise"),
        ("Черепаха", "Черепаха", "Tortoise"),
        (
            ("Герой приймає виклик зайця і виходить на старт.", "Герой принимает вызов зайца и выходит на старт.",
             "The hero accepts the hare's challenge and joins the race."),
            ("Заєць зупиняється відпочити, а герой продовжує шлях.", "Заяц останавливается отдохнуть, а герой идёт дальше.",
             "The hare stops to rest while the hero keeps going."),
            ("Послідовність допомагає герою дістатися фінішу першим.",
             "Упорство помогает герою первым добраться до финиша.", "The hero's persistence wins the race."),
        ),
    ),
    "lion": (
        ("Лев і миша", "Лев и мышь", "The Lion and the Mouse"),
        ("Миша", "Мышь", "Mouse"),
        (
            ("Лев відпускає маленького героя, який випадково його розбудив.",
             "Лев отпускает маленького героя, который случайно его разбудил.",
             "The lion frees the little hero who accidentally woke him."),
            ("Лев потрапляє в пастку, і герой вирішує його виручити.",
             "Лев попадает в ловушку, и герой решает его выручить.",
             "The lion is trapped and the hero decides to help."),
            ("Герой звільняє лева, і вони стають друзями.",
             "Герой освобождает льва, и они становятся друзьями.", "The hero frees the lion and they become friends."),
        ),
    ),
}
CATALOG.update({key: (tale.titles, tale.heroes, tale.scenes) for key, tale in TALES.items()})
SOURCE_NOTE = (
    "Original retelling of an ancient fable as documented in https://www.gutenberg.org/ebooks/21. "
    "Only the traditional plot is used; no translation, illustrations or modern edition assets."
)


def story_moments(idea: str) -> list[str]:
    parts = [part.strip(" \t\r\n-•") for part in re.split(r"(?<=[.!?])\s+|\n+", idea)]
    return [part for part in parts if part]


class Intake(BaseModel):
    mode: Literal["classic", "original"]
    step: Literal["source", "hero", "idea", "secret", "review"]
    lang: Literal["uk", "ru", "en"] = "ru"
    classic: str | None = Field(default=None, max_length=40)
    source_request: str = Field(default="", max_length=20)
    source_suggestion: str | None = Field(default=None, max_length=40)
    hero: str = Field(default="", max_length=60)
    idea: str = Field(default="", max_length=900)
    secret: HeroSecret | None = None

    @property
    def locale(self) -> int:
        return {"uk": 0, "ru": 1, "en": 2}[self.lang]

    @property
    def title(self) -> str:
        if self.classic in CATALOG:
            return f"{CATALOG[self.classic][0][self.locale]} · {self.hero}"
        return (f"Казка про {self.hero}", f"Сказка про {self.hero}", f"{self.hero}'s story")[self.locale]

    def to_draft(self) -> StoryDraft:
        if self.step != "review" or not self.hero:
            raise ValueError("Incomplete intake")
        language = self.locale
        if self.mode == "classic":
            if self.classic not in CATALOG:
                raise ValueError("Missing classic")
            title, original, moments = CATALOG[self.classic]
            source = TALES.get(self.classic)
            version = source.version if source else "Ancient fable; original retelling"
            note = (
                f"Documented older story: {source.source}. Only an independent outline of the plot is used; "
                "no text, translation, illustrations or assets of later editions."
                if source else SOURCE_NOTE
            )
            events = [event[language] for event in moments]
            chosen = ClassicSource(
                title=title[language], original_hero=original[language], child_hero=self.hero,
                public_domain_verified=True, source_version=version, verification_note=note,
            )
            entry = StoryEntry(mode=StoryMode.CLASSIC, classic=chosen)
        else:
            if not self.idea:
                raise ValueError("Missing idea")
            events = story_moments(self.idea)
            entry = None
        brief = SimpleBrief(child_hero=self.hero, characters=[self.hero], events=events, hero_secret=self.secret)
        premise = (
            f"Головний герой: {self.hero}. Напиши історію українською.",
            f"Главный герой: {self.hero}. Напиши историю на русском.",
            f"Main character: {self.hero}. Write the story in English.",
        )[language]
        sketch = ParentSketch(
            premise=premise, moments=events, hero_secret=self.secret,
            emotional_safety=(
                "Retell only the approved traditional plot in new words; do not copy any edition or translation."
                if self.mode == "classic" else ""
            ),
        )
        outline = outline_from_sketch(sketch, chapter_count=max(3, len(events)))
        return StoryDraft(
            title=self.title, hero=self.hero, entry=entry or StoryEntry(mode=StoryMode.BRIEF, brief=brief),
            parent_sketch=sketch, graph=outline.graph, design=outline.design,
            setup="; ".join(events),
        )


async def load(session, owner: int, *, lock: bool = False) -> tuple[str, Intake] | None:
    query = select(intakes.c.flow_key, intakes.c.payload).where(intakes.c.owner_id == owner)
    row = (await session.execute(query.with_for_update() if lock else query)).one_or_none()
    return (row.flow_key, Intake.model_validate_json(row.payload)) if row else None


async def _lock_navigation(session, owner: int) -> None:
    # Serialize menu/start/resume for this owner, including when no active row exists.
    if session.get_bind().dialect.name == "postgresql":
        lock_key = cast(0x4C4C000000000000 + owner, BigInteger)
        await session.execute(select(func.pg_advisory_xact_lock(lock_key)))


async def open_intake(session, owner: int, draft: Intake) -> tuple[str, Intake]:
    await _lock_navigation(session, owner)
    await session.execute(pg_insert(intakes).values(
        owner_id=owner, flow_key=secrets.token_urlsafe(9), payload=draft.model_dump_json(),
        updated_at=datetime.now(UTC),
    ).on_conflict_do_nothing(index_elements=["owner_id"]))
    saved = await load(session, owner, lock=True)
    if saved is None:
        raise RuntimeError("Intake could not be opened")
    return saved


async def store(session, owner: int, key: str, draft: Intake) -> None:
    await session.execute(update(intakes).where(
        intakes.c.owner_id == owner, intakes.c.flow_key == key,
    ).values(payload=draft.model_dump_json(), updated_at=datetime.now(UTC)))


async def remove(session, owner: int, key: str) -> None:
    await session.execute(delete(intakes).where(intakes.c.owner_id == owner, intakes.c.flow_key == key))


async def _park_active(session, owner: int) -> None:
    # Copy the exact row, preserving both its data and revision, before removing
    # it from the active form. The move is committed as one transaction.
    current = (await session.execute(select(intakes).where(
        intakes.c.owner_id == owner,
    ).with_for_update())).mappings().one_or_none()
    if current is not None:
        await session.execute(pg_insert(saved_intakes).values(**current))
        await remove(session, owner, current["flow_key"])


async def park_active(session, owner: int) -> None:
    await _lock_navigation(session, owner)
    await _park_active(session, owner)


async def list_drafts(session, owner: int) -> list[tuple[str, Intake]]:
    rows = select(intakes.c.flow_key, intakes.c.payload, intakes.c.updated_at).where(
        intakes.c.owner_id == owner,
    ).union_all(select(saved_intakes.c.flow_key, saved_intakes.c.payload, saved_intakes.c.updated_at).where(
        saved_intakes.c.owner_id == owner,
    )).subquery()
    result = await session.execute(select(rows.c.flow_key, rows.c.payload).order_by(
        rows.c.updated_at.desc(), rows.c.flow_key,
    ).limit(10))
    return [(row.flow_key, Intake.model_validate_json(row.payload)) for row in result]


async def activate_draft(session, owner: int, key: str) -> tuple[str, Intake] | None:
    await _lock_navigation(session, owner)
    active = await load(session, owner, lock=True)
    if active is not None and key == active[0]:
        return active
    saved = (await session.execute(select(saved_intakes).where(
        saved_intakes.c.owner_id == owner, saved_intakes.c.flow_key == key,
    ).with_for_update())).mappings().one_or_none()
    if saved is None:
        return None
    await _park_active(session, owner)
    # Resume with a new key: old callbacks and in-flight lookups for this
    # draft cannot act on the reactivated form.
    draft = Intake.model_validate_json(saved["payload"]).model_copy(update={
        "source_request": "", "source_suggestion": None,
    })
    new_key = secrets.token_urlsafe(9)
    await session.execute(pg_insert(intakes).values(
        owner_id=owner, flow_key=new_key, payload=draft.model_dump_json(),
        updated_at=datetime.now(UTC),
    ))
    await session.execute(delete(saved_intakes).where(
        saved_intakes.c.owner_id == owner, saved_intakes.c.flow_key == key,
    ))
    return new_key, draft
