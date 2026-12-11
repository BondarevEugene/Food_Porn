"""Private, one-time child plot decision before manuscript writing."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select, update

from app.database.session import async_session_maker
from app.little_legend.child_plot_choice import BRANCHES, ChildPlotChoice
from app.little_legend.consent import consent_status
from app.little_legend.router import StoryDraft, stories
from app.little_legend.writer_queue_store import writer_jobs

router = Router(name="little_legend_child_plot")


def _back(story_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⬅️ К написанию", callback_data=f"ll_writer_start:{story_id}"),
    ]])


@router.callback_query(F.data.startswith("ll_child_plot:"))
async def child_plot_choice(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Выбор доступен только в личном чате.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    try:
        if len(parts) not in {2, 3} or len(parts[1]) > 19:
            raise ValueError
        story_id = int(parts[1])
        if not 0 < story_id <= 9223372036854775807:
            raise ValueError
        choice = cast(ChildPlotChoice, parts[2]) if len(parts) == 3 else None
        if choice is not None and choice not in BRANCHES:
            raise ValueError
    except ValueError:
        await callback.answer("Неверный выбор.", show_alert=True)
        return
    owner_id = callback.from_user.id
    async with async_session_maker() as session:
        query = select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        )
        if choice is not None:
            query = query.with_for_update()
        raw = (await session.execute(query)).scalar_one_or_none()
        if raw is None:
            await callback.answer("Книга не найдена.", show_alert=True)
            return
        draft = StoryDraft.model_validate_json(raw)
        sketch = draft.parent_sketch
        if sketch is None or not draft.outline_approved or not consent_status(draft.consent)["terms_accepted"]:
            await callback.answer("Сначала утвердите план и примите условия.", show_alert=True)
            return
        if sketch.child_plot_choice is not None:
            message = f"✅ Выбор сохранён: {BRANCHES[sketch.child_plot_choice].label}."
            keyboard = _back(story_id)
        else:
            started = bool(
                draft.writer_job_ids
                or (draft.manuscript and (draft.manuscript.parent_approved or draft.manuscript.chapters))
                or (await session.execute(select(writer_jobs.c.job_id).where(
                    writer_jobs.c.story_id == story_id, writer_jobs.c.owner_id == owner_id,
                ).limit(1))).scalar_one_or_none()
            )
            if started:
                await callback.answer("Написание уже началось. Развязка не изменена.", show_alert=True)
                return
            if choice is None:
                keyboard = _back(story_id)
                keyboard.inline_keyboard[:0] = [
                    [InlineKeyboardButton(text=branch.label, callback_data=f"ll_child_plot:{story_id}:{key}")]
                    for key, branch in BRANCHES.items()
                ]
                message = (
                    "Как герой справится с главным испытанием?\n\n"
                    "🤝 С союзником: вместе они сделают то, что не получилось бы в одиночку.\n"
                    "🔍 С подсказкой: герой сам раскроет тайну и найдёт решение.\n\n"
                    "Ребёнок может выбрать один вариант. Выбор изменит развязку, "
                    "но не запустит написание. Можно вернуться и пропустить."
                )
            else:
                sketch.child_plot_choice = choice
                await session.execute(update(stories).where(
                    stories.c.id == story_id, stories.c.owner_id == owner_id,
                ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
                await session.commit()
                message = f"✅ Выбор сохранён: {BRANCHES[choice].label}. Написание ещё не запущено."
                keyboard = _back(story_id)
    await callback.message.answer(message, reply_markup=keyboard)
    await callback.answer()
