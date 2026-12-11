"""Owner-scoped gift narration rendered locally from one approved chapter."""
from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from hmac import compare_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.little_legend.fulfillment_queue import fulfillment_jobs
from app.little_legend.order_quotes import order_quotes
from app.little_legend.payment_entitlement import has_verified_entitlement
from app.little_legend.production_effect_ledger import (
    EffectKind,
    EffectStatus,
    get_effect,
    request_fingerprint,
    reserve_effect,
    transition_effect,
)
from app.little_legend.story_writer import MAX_CHAPTER_CHARACTERS

if TYPE_CHECKING:
    from app.little_legend.router import StoryDraft

log = logging.getLogger(__name__)
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_WAV_BYTES = 150 * 1024 * 1024


@dataclass(frozen=True)
class GiftChapter:
    quote_id: int
    text: str


def approved_narration_source(draft: StoryDraft) -> tuple[str, str] | None:
    if not draft.graph or not draft.graph.nodes or not draft.manuscript or not draft.manuscript.parent_approved:
        return None
    first = min(draft.graph.nodes, key=lambda scene: scene.order)
    chapter = next((item for item in draft.manuscript.chapters if item.scene_id == first.id), None)
    if chapter is None or not chapter.approved:
        return None
    return chapter.text, request_fingerprint({
        "scene": first.id, "revision": chapter.revision, "text": chapter.text,
    })


async def load_gift_chapter(
    session: AsyncSession, *, owner_id: int, story_id: int,
) -> GiftChapter | None:
    """Only a verified, delivered gift book unlocks its first approved chapter."""
    from app.little_legend.router import StoryDraft, stories

    row = (await session.execute(
        select(order_quotes.c.id, fulfillment_jobs.c.gift_audio_source_sha256).join(
            fulfillment_jobs,
            (fulfillment_jobs.c.quote_id == order_quotes.c.id)
            & (fulfillment_jobs.c.owner_id == order_quotes.c.owner_id),
        ).where(
            order_quotes.c.story_id == story_id,
            order_quotes.c.owner_id == owner_id,
            order_quotes.c.edition == "digital",
            order_quotes.c.package == "gift",
            fulfillment_jobs.c.delivered_at.is_not(None),
            fulfillment_jobs.c.telegram_message_id > 0,
        )
    )).mappings().one_or_none()
    if row is None or row["gift_audio_source_sha256"] is None:
        return None
    quote_id = row["id"]
    if not await has_verified_entitlement(session, quote_id=quote_id, owner_id=owner_id):
        return None
    raw = await session.scalar(select(stories.c.data).where(
        stories.c.id == story_id, stories.c.owner_id == owner_id,
    ))
    if raw is None:
        return None
    source = approved_narration_source(StoryDraft.model_validate_json(raw))
    if source is None or not compare_digest(source[1], row["gift_audio_source_sha256"]):
        return None
    return GiftChapter(quote_id, source[0])


def narration_voice(text: str, *, fallback: str) -> str:
    if not re.search("[А-Яа-яЁёІіЇїЄєҐґ]", text):
        return "en"
    if re.search("[ІіЇїЄєҐґ]", text):
        return "uk"
    if re.search("[ЫыЭэЪъЁё]", text):
        return "ru"
    return "uk" if fallback == "uk" else "ru"


def synthesize_gift_chapter(text: str, *, voice: str) -> bytes:
    """Local, bounded CPU narration. Only stdin and a private temporary directory."""
    text = text.strip()
    if not text or len(text) > MAX_CHAPTER_CHARACTERS or voice not in {"uk", "ru", "en"}:
        raise ValueError("Invalid narration input")
    with TemporaryDirectory(prefix="ll-audio-") as directory:
        wav = Path(directory) / "chapter.wav"
        audio = Path(directory) / "chapter.mp3"
        subprocess.run(
            ["espeak-ng", "-b", "1", "-v", voice, "-s", "145", "-w", str(wav), "--stdin"],
            input=text.encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=25, check=True,
        )
        if not 44 < wav.stat().st_size <= MAX_WAV_BYTES:
            raise ValueError("Narration WAV is missing or too large")
        subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(wav),
             "-map_metadata", "-1", "-codec:a", "libmp3lame", "-b:a", "48k",
             "-fs", str(MAX_AUDIO_BYTES), str(audio)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40, check=True,
        )
        if not 128 < audio.stat().st_size < MAX_AUDIO_BYTES:
            raise ValueError("Narration MP3 is missing or too large")
        return audio.read_bytes()


def gift_audio_identity(*, owner_id: int, story_id: int, quote_id: int) -> dict:
    digest = request_fingerprint({
        "artifact": "gift-chapter-one-v1", "owner": owner_id, "story": story_id, "quote": quote_id,
    })
    return dict(
        effect_key=f"llgiftspeech:{digest}", owner_id=owner_id, story_id=story_id,
        kind=EffectKind.TELEGRAM_GIFT_AUDIO, request_sha256=digest,
    )


async def dispatch_gift_audio(
    *, owner_id: int, story_id: int, quote_id: int, send: Callable[[], Awaitable[int]],
) -> EffectStatus:
    """Only one send per gift order; an ambiguous send never retries."""
    identity = gift_audio_identity(owner_id=owner_id, story_id=story_id, quote_id=quote_id)
    effect, _ = await reserve_effect(**identity)
    if effect.status != EffectStatus.RESERVED:
        return effect.status
    key = {name: identity[name] for name in ("effect_key", "owner_id", "story_id")}
    try:
        await transition_effect(
            **key, expected_status=EffectStatus.RESERVED, next_status=EffectStatus.DISPATCHED,
        )
    except PermissionError:
        current = await get_effect(**identity)
        return current.status if current else EffectStatus.UNCERTAIN
    try:
        receipt = await send()
        if type(receipt) is not int or receipt <= 0:
            raise ValueError("No valid Telegram acknowledgement")
    except Exception as exc:
        log.warning("gift_audio_unconfirmed story=%d error=%s", story_id, type(exc).__name__)
        try:
            await transition_effect(
                **key, expected_status=EffectStatus.DISPATCHED, next_status=EffectStatus.UNCERTAIN,
            )
        except Exception as db_exc:
            log.error("gift_audio_reconciliation_failed story=%d error=%s", story_id, type(db_exc).__name__)
        return EffectStatus.UNCERTAIN
    try:
        await transition_effect(
            **key, expected_status=EffectStatus.DISPATCHED, next_status=EffectStatus.CONFIRMED,
            provider_reference=str(receipt),
        )
    except Exception as exc:
        log.error("gift_audio_receipt_failed story=%d error=%s", story_id, type(exc).__name__)
        return EffectStatus.UNCERTAIN
    return EffectStatus.CONFIRMED
