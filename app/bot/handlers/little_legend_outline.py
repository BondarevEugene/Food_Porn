"""Owner-scoped Telegram review of Little Legend parental story plans."""
from __future__ import annotations

from datetime import UTC, datetime
from html import escape

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select, update

from app.bot.handlers.little_legend_context_help import (
    help_button,
    selected_language,
    stage_message,
)
from app.bot.handlers.wallpaper import text_for
from app.database.session import async_session_maker
from app.little_legend.pilot_navigation import linear_pilot
from app.little_legend.router import StoryDraft, stories
from app.little_legend.story_modes import StoryMode
from app.little_legend.telegram_writer_readiness import chapter_readiness

router = Router(name="little_legend_outline")


def _keyboard(
    story_id: int, *, approvable: bool, classic_blocked: bool = False, lang: str = "ru",
) -> InlineKeyboardMarkup:
    rows = []
    if classic_blocked:
        rows.append([InlineKeyboardButton(
            text=text_for(lang, "✨ Створити власну казку", "✨ Создать свою сказку", "✨ Create an original story"),
            callback_data=f"ll_outline_original:{story_id}",
        )])
    elif approvable:
        rows.append([InlineKeyboardButton(
            text="✅ Утвердить план",
            callback_data=f"ll_outline_approve:{story_id}",
        )])
    rows.append([InlineKeyboardButton(
        text=text_for(lang, "⬅️ До книги", "⬅️ К книге", "⬅️ Back to book"), callback_data=f"ll_book:{story_id}",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _story_id(callback: CallbackQuery) -> int | None:
    try:
        value = int((callback.data or "").split(":", 1)[1])
        return value if value > 0 else None
    except (IndexError, ValueError):
        return None


def _preview(draft: StoryDraft) -> str:
    if draft.graph is None:
        return "План пока не составлен."
    parts = [
        f"{node.order}. {(node.summary or node.goal or 'Сцена без описания')[:180]}"
        for node in draft.graph.nodes[:12]
    ]
    return "📖 План книги:\n\n" + "\n".join(parts)


@router.callback_query(F.data.startswith("ll_outline:"))
async def show_outline(callback: CallbackQuery) -> None:
    story_id = _story_id(callback)
    if story_id is None or callback.message is None:
        await callback.answer("Неверная книга", show_alert=True)
        return
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    if await send_little_legend_outline(callback.message, callback.from_user, story_id):
        await callback.answer()
    else:
        await callback.answer("Книга не найдена", show_alert=True)


async def send_little_legend_outline(target: Message, user, story_id: int) -> bool:
    """Show the next actionable step immediately after saving the intake."""
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id,
            stories.c.owner_id == user.id,
        ))).scalar_one_or_none()
    if raw is None:
        return False
    return await render_little_legend_outline(
        target, user, story_id, StoryDraft.model_validate_json(raw), await selected_language(user),
    )


async def render_little_legend_outline(target: Message, user, story_id: int, draft: StoryDraft, lang: str) -> bool:
    classic_blocked = (
        draft.entry.mode == StoryMode.CLASSIC
        and (
            draft.entry.classic is None
            or not draft.entry.classic.public_domain_verified
        )
    )
    approvable = (
        draft.graph is not None and draft.parent_sketch is not None
        and not (draft.outline_approved and draft.entry.plan_approved) and not classic_blocked
    )
    keyboard = _keyboard(story_id, approvable=approvable, classic_blocked=classic_blocked, lang=lang)
    if classic_blocked:
        message = text_for(
            lang,
            "Адаптацію призупинено: права на цю версію казки не перевірено.\n\n"
            "Можна почати власну історію з тим самим героєм. Чернетка адаптації залишиться у «Моїх книгах».",
            "Адаптация приостановлена: права на эту версию сказки не проверены.\n\n"
            "Можно начать свою историю с тем же героем. Черновик адаптации останется в «Моих книгах».",
            "Adaptation is paused: the rights for this version haven’t been verified.\n\n"
            "You can start an original story with the same hero. Your adaptation draft stays in My books.",
        )
    else:
        status = "\n\n✅ План уже утверждён." if draft.outline_approved and draft.entry.plan_approved else ""
        if linear_pilot(story_id):
            if draft.outline_approved and draft.entry.plan_approved:
                from app.bot.handlers.little_legend import send_little_legend_book_step

                return await send_little_legend_book_step(target, user, story_id)
            message = escape(_preview(draft) + status)
        else:
            keyboard.inline_keyboard.insert(-1, [help_button(lang, "outline", story_id)])
            message = escape(_preview(draft) + status) + "\n\n" + stage_message(lang, "outline")
    await target.answer(
        message, parse_mode="HTML", reply_markup=keyboard,
    )
    return True


@router.callback_query(F.data.startswith("ll_outline_approve:"))
async def approve_outline(callback: CallbackQuery) -> None:
    story_id = _story_id(callback)
    if story_id is None or callback.message is None:
        await callback.answer("Неверная книга", show_alert=True)
        return
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id,
            stories.c.owner_id == callback.from_user.id,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            await callback.answer("Книга не найдена", show_alert=True)
            return
        draft = StoryDraft.model_validate_json(raw)
        if draft.graph is None or draft.parent_sketch is None:
            await callback.answer("Сначала создайте план", show_alert=True)
            return
        if draft.entry.mode == StoryMode.CLASSIC and (
            draft.entry.classic is None
            or not draft.entry.classic.public_domain_verified
        ):
            await callback.answer("Сначала подтвердите права на источник", show_alert=True)
            return
        if draft.manuscript is not None and draft.manuscript.chapters:
            await callback.answer("У книги уже есть рукопись", show_alert=True)
            return
        draft.outline_approved = True
        draft.entry.plan_approved = True
        await session.execute(update(stories).where(
            stories.c.id == story_id,
            stories.c.owner_id == callback.from_user.id,
        ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    await callback.message.answer(
        "✅ План утверждён. Это не запускает платную генерацию. "
        "Для написания глав ещё нужны профиль героя и согласие на AI.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="▶ Проверить героя" if linear_pilot(story_id) else "▶ Продолжить создание книги",
                                callback_data=f"ll_hero_review:{story_id}" if linear_pilot(story_id) else f"ll_book:{story_id}")],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_writer_ready:"))
async def show_writer_readiness(callback: CallbackQuery) -> None:
    story_id = _story_id(callback)
    if story_id is None or callback.message is None:
        await callback.answer("Неверная книга", show_alert=True)
        return
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id,
            stories.c.owner_id == callback.from_user.id,
        ))).scalar_one_or_none()
    if raw is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    report = chapter_readiness(StoryDraft.model_validate_json(raw))
    if report["ready"]:
        text = (
            "✅ Основные условия написания глав выполнены. "
            "Платная генерация не запущена. "
            "Следующий шаг — отдельное подтверждение запуска."
        )
    else:
        text = "🧩 Что осталось до написания книги:\n\n" + "\n".join(
            f"• {reason}" for reason in report["blockers"]
        )
    await callback.message.answer(
        text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="▶ К следующему этапу", callback_data=f"ll_book:{story_id}")],
        ]),
    )
    await callback.answer()
