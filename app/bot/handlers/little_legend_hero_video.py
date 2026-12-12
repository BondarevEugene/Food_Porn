"""Optional closed-pilot video UX, separate from all mandatory book stages."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, replace
from secrets import token_hex
from time import monotonic

from aiogram import F, Router
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from app.little_legend.gift_audio import narration_voice
from app.little_legend.hero_video import (
    VOICES,
    configured_for,
    delivery_identity,
    dispatch_hero_video,
    load_scene,
    normalize_script,
    render_hero_video,
    voice_preview,
)
from app.little_legend.production_effect_ledger import EffectStatus, get_effect

log = logging.getLogger(__name__)
router = Router(name="little_legend_hero_video")
_RENDER_SLOT = asyncio.Semaphore(1)
_TIMEOUT = 15 * 60
# Closed one-owner pilot. Text is never persisted/logged or sent to any AI provider.
# On restart the parent can reopen the completed book and begin again.
_sessions: dict[int, VideoDraft] = {}


@dataclass(frozen=True)
class VideoDraft:
    story: int
    release_id: str
    art_sha256: str
    expires: float
    nonce: str
    prompt_id: int = 0
    text: str = ""
    language: str = ""
    voice: str = ""


def _buttons(*rows: tuple[str, str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=callback)] for label, callback in rows
    ])


def video_button(*, owner_id: int, story_id: int) -> InlineKeyboardButton | None:
    """Only offer this on cards where PDF delivery has been confirmed."""
    if not configured_for(owner_id=owner_id, story_id=story_id):
        return None
    return InlineKeyboardButton(text="🎬 Оживить героя", callback_data=f"llvid:{story_id}")


async def offer_after_pdf(message: Message, *, owner_id: int, story_id: int) -> None:
    if message.chat.type != "private" or message.chat.id != owner_id:
        return
    button = video_button(owner_id=owner_id, story_id=story_id)
    if button is not None:
        try:
            await message.answer(
                "Книга уже у тебя. Хочешь ещё минутную историю от героя?",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
            )
        except Exception as exc:
            # Offering an optional add-on is not part of the PDF delivery receipt.
            log.warning("hero_video_offer_failed error=%s", type(exc).__name__)


def _save(owner: int, item: VideoDraft) -> None:
    _sessions[owner] = item
    nonce = item.nonce

    def expire() -> None:
        current = _sessions.get(owner)
        if current is not None and current.nonce == nonce:
            _sessions.pop(owner, None)

    asyncio.get_running_loop().call_later(max(0, item.expires - monotonic()), expire)


def _context(owner: int) -> VideoDraft | None:
    item = _sessions.get(owner)
    if item is None:
        return None
    if item.expires <= monotonic() or not configured_for(owner_id=owner, story_id=item.story):
        _sessions.pop(owner, None)
        return None
    return item


def _private(callback: CallbackQuery) -> bool:
    return (
        isinstance(callback.message, Message)
        and callback.message.chat.type == "private"
        and callback.message.chat.id == callback.from_user.id
    )


def _back(item: VideoDraft) -> tuple[str, str]:
    return ("К готовой книге", f"llvidback:{item.nonce}")


async def _prompt(message: Message, *, owner: int, item: VideoDraft) -> None:
    # Disable all prior preview buttons and avoid intercepting plain book-wizard messages.
    token = token_hex(8)
    prompt = await message.answer(
        "Что герой скажет о сказке? Ответь на это сообщение своим текстом. "
        "Для минуты обычно хватает 100–125 слов. Можешь вернуться к книге через /books.",
        reply_markup=ForceReply(selective=False, input_field_placeholder="Слова героя"),
        parse_mode=None,
    )
    _save(owner, replace(
        item, nonce=token, prompt_id=prompt.message_id, expires=monotonic() + _TIMEOUT,
        text="", language="", voice="",
    ))


async def _delivery_note(message: Message, status: EffectStatus) -> None:
    note = (
        "Видео уже отправлено в этот чат."
        if status == EffectStatus.CONFIRMED
        else "Подтверждения отправки пока нет. Проверь чат: повторно бот не отправит."
    )
    await message.answer(note)


@router.callback_query(F.data.startswith("llvid:"))
async def open_hero_video(callback: CallbackQuery) -> None:
    key = re.fullmatch(r"llvid:([1-9][0-9]{0,9})", callback.data or "")
    if not key or not _private(callback):
        await callback.answer("Видео доступно только владельцу книги.", show_alert=True)
        return
    story = int(key[1])
    owner = callback.from_user.id
    if not configured_for(owner_id=owner, story_id=story):
        await callback.answer("Ролик для этой книги недоступен.", show_alert=True)
        return
    await callback.answer()
    try:
        scene = await load_scene(owner_id=owner, story_id=story)
        effect = await get_effect(**delivery_identity(owner_id=owner, story_id=story, release_id=scene.release_id))
        if effect and effect.status != EffectStatus.RESERVED:
            await _delivery_note(callback.message, effect.status)
            return
        item = VideoDraft(
            story, scene.release_id, hashlib.sha256(scene.art).hexdigest(),
            monotonic() + _TIMEOUT, token_hex(8),
        )
        await _prompt(callback.message, owner=owner, item=item)
    except Exception as exc:
        log.warning("hero_video_open_failed error=%s", type(exc).__name__)
        await callback.message.answer("Ролик доступен после получения готовой книги с утверждённым рисунком.")


def _is_expected_reply(message: Message) -> bool:
    if (
        message.chat.type != "private" or message.from_user is None
        or message.chat.id != message.from_user.id or message.reply_to_message is None
        or not message.text or message.text.startswith("/")
    ):
        return False
    item = _context(message.from_user.id)
    return item is not None and item.prompt_id == message.reply_to_message.message_id


@router.message(_is_expected_reply)
async def receive_hero_words(message: Message) -> None:
    owner = message.from_user.id
    item = _context(owner)
    if item is None or not _is_expected_reply(message):
        return
    try:
        text = normalize_script(message.text)
    except ValueError:
        await message.answer("Пришли обычный текст до 1 000 знаков ответом на тот же вопрос.")
        return
    language_code = (message.from_user.language_code or "ru").split("-", 1)[0]
    item = replace(item, nonce=token_hex(8), prompt_id=0, text=text,
                   language=narration_voice(text, fallback=language_code))
    _save(owner, item)
    await _voice_choices(message, item)


async def _voice_choices(message: Message, item: VideoDraft) -> None:
    await message.answer(
        "Теперь выбери голос. Это синтетические голоса, голос реального человека не копируем.",
        reply_markup=_buttons(
            ("Мальчик · мультяшный", f"llvidvoice:boy:{item.nonce}"),
            ("Девочка · мультяшный", f"llvidvoice:girl:{item.nonce}"),
            ("Взрослый мужской", f"llvidvoice:man:{item.nonce}"),
            ("Взрослый женский", f"llvidvoice:woman:{item.nonce}"),
            _back(item),
        ),
    )


def _verified_button(callback: CallbackQuery, nonce: str) -> VideoDraft | None:
    if not _private(callback):
        return None
    item = _context(callback.from_user.id)
    return item if item and item.nonce == nonce else None


@router.callback_query(F.data.startswith("llvidvoice:"))
async def choose_video_voice(callback: CallbackQuery) -> None:
    match = re.fullmatch(r"llvidvoice:([a-z]+):([a-f0-9]{16})", callback.data or "")
    item = _verified_button(callback, match[2]) if match else None
    if item is None or not item.text or match[1] not in VOICES:
        await callback.answer("Открой ролик заново из готовой книги.", show_alert=True)
        return
    if _RENDER_SLOT.locked():
        await callback.answer("Звук ещё готовится. Попробуй чуть позже.", show_alert=True)
        return
    owner = callback.from_user.id
    voice = match[1]
    await callback.answer("Готовлю пробу голоса")
    async with _RENDER_SLOT:
        try:
            sample = await asyncio.to_thread(
                voice_preview, item.text, language=item.language, voice=voice,
            )
            if _context(owner) != item:
                return
            chosen = replace(item, nonce=token_hex(8), voice=voice)
            _save(owner, chosen)
            await callback.message.answer_audio(
                BufferedInputFile(sample, filename="Little-Legend-voice.mp3"),
                title="Проба голоса героя",
            )
            await callback.message.answer(
                "Проверь текст и послушай голос. Только после подтверждения начнём собирать ролик.\n\n"
                + item.text, parse_mode=None,
                reply_markup=_buttons(
                    ("✅ Подтвердить и сделать видео", f"llvidok:{chosen.nonce}"),
                    ("Другой голос", f"llvidvoices:{chosen.nonce}"),
                    ("Изменить текст", f"llvidedit:{chosen.nonce}"),
                    _back(chosen),
                ),
            )
        except Exception as exc:
            log.warning("hero_video_preview_failed error=%s", type(exc).__name__)
            if (current := _context(owner)) is not None and current.story == item.story:
                await callback.message.answer(
                    "Не удалось подготовить голос. Текст книги не изменился.",
                    reply_markup=_buttons(("Другой голос", f"llvidvoices:{current.nonce}"), _back(current)),
                )


@router.callback_query(F.data.startswith("llvidvoices:"))
async def change_hero_video_voice(callback: CallbackQuery) -> None:
    item = _verified_button(callback, (callback.data or "").partition(":")[2])
    if item is None or not item.text:
        await callback.answer("Открой ролик заново из готовой книги.", show_alert=True)
        return
    await callback.answer()
    item = replace(item, nonce=token_hex(8), voice="")
    _save(callback.from_user.id, item)
    await _voice_choices(callback.message, item)


@router.callback_query(F.data.startswith("llvidedit:"))
async def edit_hero_video(callback: CallbackQuery) -> None:
    item = _verified_button(callback, (callback.data or "").partition(":")[2])
    if item is None:
        await callback.answer("Открой ролик заново из готовой книги.", show_alert=True)
        return
    await callback.answer()
    await _prompt(callback.message, owner=callback.from_user.id, item=item)


@router.callback_query(F.data.startswith("llvidback:"))
async def back_from_hero_video(callback: CallbackQuery) -> None:
    item = _verified_button(callback, (callback.data or "").partition(":")[2])
    if item is None:
        await callback.answer("Книга по-прежнему в «Мои книги».", show_alert=True)
        return
    _sessions.pop(callback.from_user.id, None)
    await callback.answer()
    from app.bot.handlers.little_legend import send_little_legend_book_step
    if not await send_little_legend_book_step(callback.message, callback.from_user, item.story):
        await callback.message.answer(
            "Книга по-прежнему в «Мои книги».",
            reply_markup=_buttons(("Мои книги", "ll_books")),
        )


@router.callback_query(F.data.startswith("llvidok:"))
async def confirm_video(callback: CallbackQuery) -> None:
    item = _verified_button(callback, (callback.data or "").partition(":")[2])
    if item is None or not item.text or not item.voice:
        await callback.answer("Сначала открой свежую пробу голоса.", show_alert=True)
        return
    if _RENDER_SLOT.locked():
        await callback.answer("Ролик уже собирается. Попробуй чуть позже.", show_alert=True)
        return
    owner = callback.from_user.id
    await callback.answer("Ролик собирается")
    async with _RENDER_SLOT:
        try:
            if _context(owner) != item:
                return
            scene = await load_scene(owner_id=owner, story_id=item.story)
            if (scene.release_id, hashlib.sha256(scene.art).hexdigest()) != (item.release_id, item.art_sha256):
                raise PermissionError("Book or artwork changed after approval")
            identity = delivery_identity(owner_id=owner, story_id=item.story, release_id=scene.release_id)
            effect = await get_effect(**identity)
            if effect and effect.status != EffectStatus.RESERVED:
                await _delivery_note(callback.message, effect.status)
                return
            await callback.message.answer("Собираю ролик. Книга уже готова, ждать в этом меню не нужно.")
            mp4 = await asyncio.to_thread(
                render_hero_video, scene.art, text=item.text, language=item.language, voice=item.voice,
            )
            if _context(owner) != item:
                return
            fresh = await load_scene(owner_id=owner, story_id=item.story)
            if (fresh.release_id, hashlib.sha256(fresh.art).hexdigest()) != (item.release_id, item.art_sha256):
                raise PermissionError("Book or artwork changed during rendering")
            if _context(owner) != item:
                return
        except ValueError as exc:
            # Expose only the known duration error, never private input or system details.
            duration = str(exc) in {"Voice text exceeds 60 seconds", "Voice text is shorter than 45 seconds"}
            await callback.message.answer(
                "Текст не укладывается в 45–60 секунд. Отредактируй его."
                if duration else "Не удалось собрать видео. Книга сохранена.",
                reply_markup=_buttons(("Изменить текст", f"llvidedit:{item.nonce}"), _back(item)),
            )
            return
        except Exception as exc:
            log.warning("hero_video_render_failed error=%s", type(exc).__name__)
            await callback.message.answer("Не удалось собрать видео. Книга сохранена.")
            return

        async def send() -> int:
            sent = await callback.message.answer_video(
                BufferedInputFile(mp4, filename=f"Little-Legend-{item.story}-hero.mp4"),
                caption="Минута с героем · синтетический голос",
                supports_streaming=True,
            )
            return sent.message_id

        try:
            status = await dispatch_hero_video(identity, send)
            if _context(owner) == item:
                _sessions.pop(owner, None)
            if status != EffectStatus.CONFIRMED:
                await _delivery_note(callback.message, status)
        except Exception as exc:
            log.warning("hero_video_delivery_failed error=%s", type(exc).__name__)
            await _delivery_note(callback.message, EffectStatus.UNCERTAIN)
