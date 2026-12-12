"""Shared definition of the pilot-only customer route."""
import os

from aiogram.exceptions import TelegramBadRequest


def linear_pilot(story_id: int) -> bool:
    # Preserve the operator-configured preview/PDF workflow for the sample book.
    return os.getenv("APP_ENV") == "pilot" and os.getenv("LL_PILOT_COVER_STORY_ID") != str(story_id)


async def refresh_pilot_card(callback, text, keyboard, *, parse_mode=None) -> None:
    """Reuse the status card. Only send another message when Telegram cannot edit it."""
    try:
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode=parse_mode)
    except TelegramBadRequest as exc:
        reason = exc.message.casefold()
        if "message is not modified" in reason:
            await callback.answer("Пока без изменений")
            return
        if "message can't be edited" not in reason and "message to edit not found" not in reason:
            raise
        await callback.message.answer(text, reply_markup=keyboard, parse_mode=parse_mode)
    await callback.answer()
