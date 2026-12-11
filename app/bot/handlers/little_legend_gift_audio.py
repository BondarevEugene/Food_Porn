"""Private audio download for the owner of a fulfilled gift book."""
from __future__ import annotations

import asyncio
import logging

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

from app.database.session import async_session_maker
from app.little_legend.gift_audio import (
    dispatch_gift_audio,
    gift_audio_identity,
    load_gift_chapter,
    narration_voice,
    synthesize_gift_chapter,
)
from app.little_legend.production_effect_ledger import EffectStatus, get_effect

log = logging.getLogger(__name__)
router = Router(name="little_legend_gift_audio")
_AUDIO_SLOT = asyncio.Semaphore(1)


async def _delivery_message(callback: CallbackQuery, status: EffectStatus) -> None:
    if status == EffectStatus.CONFIRMED:
        await callback.message.answer("Озвучка уже отправлена в этот чат.")
    else:
        await callback.message.answer("Проверьте чат: подтверждения отправки нет. Автоповтора не будет.")


@router.callback_query(F.data.startswith("ll:gift:deliver:"))
async def send_gift_chapter_audio(callback: CallbackQuery) -> None:
    if (
        callback.message is None or callback.message.chat.type != "private"
        or callback.message.chat.id != callback.from_user.id
    ):
        await callback.answer("Озвучка доступна только в личном чате.", show_alert=True)
        return
    raw_id = (callback.data or "").rsplit(":", 1)[-1]
    if not raw_id.isascii() or not raw_id.isdecimal() or len(raw_id) > 10:
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    story_id = int(raw_id)
    if not 0 < story_id <= 2_147_483_647:
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    owner_id = callback.from_user.id
    if _AUDIO_SLOT.locked():
        await callback.answer("Сейчас готовится озвучка. Попробуйте чуть позже.", show_alert=True)
        return
    await callback.answer("Проверяю подарочный выпуск")
    async with _AUDIO_SLOT:
        try:
            async with async_session_maker() as session:
                chapter = await load_gift_chapter(session, owner_id=owner_id, story_id=story_id)
            if chapter is None:
                await callback.message.answer("Озвучка доступна после получения подарочного PDF.")
                return
            identity = gift_audio_identity(owner_id=owner_id, story_id=story_id, quote_id=chapter.quote_id)
            previous = await get_effect(**identity)
            if previous and previous.status != EffectStatus.RESERVED:
                await _delivery_message(callback, previous.status)
                return
            language = (callback.from_user.language_code or "ru").split("-", 1)[0].lower()
            audio = await asyncio.to_thread(
                synthesize_gift_chapter, chapter.text, voice=narration_voice(chapter.text, fallback=language),
            )
        except Exception as exc:
            log.warning("gift_chapter_unavailable story=%d error=%s", story_id, type(exc).__name__)
            await callback.message.answer("Не удалось подготовить озвучку. Книга сохранена.")
            return

        async def send() -> int:
            sent = await callback.message.answer_audio(
                BufferedInputFile(audio, filename=f"Little-Legend-{story_id}-chapter-1.mp3"),
                title="Little Legend · Глава 1",
            )
            return sent.message_id

        try:
            status = await dispatch_gift_audio(
                owner_id=owner_id, story_id=story_id, quote_id=chapter.quote_id, send=send,
            )
        except Exception:
            await callback.message.answer("Журнал отправки недоступен. Проверьте чат перед повтором.")
            return
        if status != EffectStatus.CONFIRMED:
            await _delivery_message(callback, status)
