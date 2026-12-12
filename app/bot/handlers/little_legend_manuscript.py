"""Explicit parent review of completed Little Legend chapters in Telegram."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import HTTPException
from sqlalchemy import select

from app.database.session import async_session_maker
from app.little_legend.child_plot_choice import BRANCHES
from app.little_legend.manuscript_repository import (
    approve_chapter,
    mutate_owned_manuscript,
)
from app.little_legend.pilot_navigation import linear_pilot, refresh_pilot_card
from app.little_legend.router import StoryDraft, stories
from app.little_legend.story_writer import StoryManuscript, manuscript_review
from app.little_legend.writer_queue_status import WriterProgress, writer_progress

router = Router(name="little_legend_manuscript")


def review_text(draft: StoryDraft) -> str:
    """Do not claim final approval for missing or unexpected chapters."""
    if draft.graph is None:
        return "Сначала нужен план книги."
    manuscript = draft.manuscript or StoryManuscript(hero_name=draft.hero)
    report = manuscript_review(manuscript, draft.graph)
    chapters = {chapter.scene_id: chapter for chapter in manuscript.chapters}
    lines = ["📖 Проверка рукописи"]
    for node in sorted(draft.graph.nodes, key=lambda item: item.order):
        chapter = chapters.get(node.id)
        status = "⏳ Не написана" if chapter is None else (
            "✅ Утверждена" if chapter.approved else "📝 Требует проверки"
        )
        lines.append(f"{node.order}. {node.title}: {status}")
    choice = draft.parent_sketch.child_plot_choice if draft.parent_sketch is not None else None
    if choice and not manuscript.parent_approved:
        lines.append(
            f"🎲 Выбор ребёнка: {BRANCHES[choice].label}. "
            "Перед утверждением проверьте, что именно он меняет развязку."
        )
    if report["unexpected_scenes"]:
        lines.append("⚠️ Обнаружены главы вне утверждённого плана.")
    lines.append(
        "Итоговое утверждение: "
        + ("да" if manuscript.parent_approved else "нет")
    )
    return "\n".join(lines)


def _markup(story_id: int, draft: StoryDraft) -> InlineKeyboardMarkup:
    rows = []
    if draft.graph is not None and draft.manuscript is not None:
        chapters = {item.scene_id: item for item in draft.manuscript.chapters}
        for index, node in enumerate(
            sorted(draft.graph.nodes, key=lambda item: item.order),
        ):
            chapter = chapters.get(node.id)
            if chapter is not None:
                rows.append([InlineKeyboardButton(
                    text=f"📖 Читать главу {node.order}",
                    callback_data=f"ll_chapter:{story_id}:{index}",
                )])
        report = manuscript_review(draft.manuscript, draft.graph)
        if (
            not report["missing_scenes"]
            and not report["unexpected_scenes"]
            and not report["unapproved_scenes"]
            and not draft.manuscript.parent_approved
        ):
            rows.append([InlineKeyboardButton(
                text="✅ Утвердить всю рукопись",
                callback_data=f"ll_manuscript_final:{story_id}",
            )])
    rows.append([InlineKeyboardButton(
        text="⬅️ К книге", callback_data=f"ll_book:{story_id}",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _pilot_review(story_id: int, draft: StoryDraft, progress: WriterProgress) -> tuple[str, InlineKeyboardMarkup]:
    manuscript = draft.manuscript
    label, action = "📚 Мои книги", "ll_books"
    if draft.graph is None:
        text = "Сначала проверьте план истории."
        label, action = "▶ К плану", f"ll_outline:{story_id}"
    elif manuscript is not None and manuscript.parent_approved:
        text = "Рукопись утверждена."
        label, action = "▶ К иллюстрациям", f"ll_art_ready:{story_id}"
    else:
        nodes = sorted(draft.graph.nodes, key=lambda node: node.order)
        chapters = {chapter.scene_id: chapter for chapter in manuscript.chapters} if manuscript else {}
        text = f"📖 Готово глав: {sum(node.id in chapters for node in nodes)} из {len(nodes)}."
        for index, node in enumerate(nodes):
            chapter = chapters.get(node.id)
            if chapter is None:
                text += "\n" + (progress.message() or "Следующая глава пока не готова.")
                if not progress.started and not draft.writer_job_ids and not chapters:
                    text = "План сохранён. Подтверди запуск написания глав."
                    label, action = "▶ К написанию", f"ll_writer_start:{story_id}"
                else:
                    label, action = "Обновить статус", f"ll_chapter_status:{story_id}"
                break
            if not chapter.approved:
                text += f"\nТеперь прочитай главу {node.order}."
                label, action = f"📖 Читать главу {node.order}", f"ll_chapter:{story_id}:{index}"
                break
        else:
            if manuscript and manuscript_review(manuscript, draft.graph)["unexpected_scenes"]:
                text += "\nРукопись не совпадает с планом. Нужна проверка на стороне пилота."
            elif chapters and nodes:
                label, action = "✅ Утвердить рукопись", f"ll_manuscript_final:{story_id}"
    return text, InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=label, callback_data=action),
    ]])


async def _owned(story_id: int, owner_id: int) -> StoryDraft | None:
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id,
            stories.c.owner_id == owner_id,
        ))).scalar_one_or_none()
    return StoryDraft.model_validate_json(raw) if raw is not None else None


def _parse(callback: CallbackQuery, count: int) -> list[int] | None:
    try:
        values = [int(value) for value in (callback.data or "").split(":")[1:]]
        if len(values) != count or any(value < 0 for value in values):
            return None
        if values[0] <= 0:
            return None
        return values
    except ValueError:
        return None


@router.callback_query(F.data.startswith("ll_manuscript_review:"))
async def show_review(callback: CallbackQuery) -> None:
    ids = _parse(callback, 1)
    if ids is None or callback.message is None:
        await callback.answer("Неверная книга", show_alert=True)
        return
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    if await _send_review(callback.message, callback.from_user.id, ids[0]):
        await callback.answer()
    else:
        await callback.answer("Книга не найдена", show_alert=True)


async def _review_response(owner: int, story_id: int) -> tuple[str, InlineKeyboardMarkup] | None:
    draft = await _owned(story_id, owner)
    if draft is None:
        return None
    if linear_pilot(story_id):
        progress = WriterProgress()
        if draft.manuscript is None or not draft.manuscript.parent_approved:
            progress = await writer_progress(owner_id=owner, story_id=story_id)
        return _pilot_review(story_id, draft, progress)
    return review_text(draft), _markup(story_id, draft)


async def _send_review(message, owner: int, story_id: int) -> bool:
    result = await _review_response(owner, story_id)
    if result is None:
        return False
    text, markup = result
    await message.answer(text, reply_markup=markup)
    return True


@router.callback_query(F.data.startswith("ll_chapter_status:"))
async def refresh_chapter_status(callback: CallbackQuery) -> None:
    """Refresh one pilot message instead of adding another waiting screen."""
    ids = _parse(callback, 1)
    message = callback.message
    if (
        ids is None or message is None or message.chat.type != "private"
        or message.chat.id != callback.from_user.id or not linear_pilot(ids[0])
    ):
        await callback.answer("Открой свою книгу в личном чате.", show_alert=True)
        return
    await refresh_pilot_manuscript(callback, ids[0])


async def refresh_pilot_manuscript(callback: CallbackQuery, story_id: int) -> None:
    """Use the same next-action card for submission, repeat taps and refresh."""
    result = await _review_response(callback.from_user.id, story_id)
    if result is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    text, markup = result
    await refresh_pilot_card(callback, text, markup)


@router.callback_query(F.data.startswith("ll_chapter:"))
async def show_chapter(callback: CallbackQuery) -> None:
    ids = _parse(callback, 2)
    if ids is None or callback.message is None:
        await callback.answer("Неверная глава", show_alert=True)
        return
    story_id, index = ids
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    draft = await _owned(story_id, callback.from_user.id)
    if draft is None or draft.graph is None or draft.manuscript is None:
        await callback.answer("Рукопись не найдена", show_alert=True)
        return
    nodes = sorted(draft.graph.nodes, key=lambda item: item.order)
    if index >= len(nodes):
        await callback.answer("Неверная глава", show_alert=True)
        return
    chapter = next(
        (item for item in draft.manuscript.chapters
         if item.scene_id == nodes[index].id), None,
    )
    if chapter is None:
        await callback.answer("Глава ещё не написана", show_alert=True)
        return
    # Telegram messages are limited to 4096 characters.
    await callback.message.answer(
        f"📖 Глава {nodes[index].order}: {nodes[index].title}", parse_mode=None,
    )
    for start in range(0, len(chapter.text), 3500):
        await callback.message.answer(chapter.text[start:start + 3500], parse_mode=None)
    rows = []
    if not chapter.approved:
        rows.append([InlineKeyboardButton(
            text="✅ Утвердить эту главу",
            callback_data=f"ll_chapter_approve:{story_id}:{index}",
        )])
    if chapter.approved or not linear_pilot(story_id):
        rows.append([InlineKeyboardButton(
            text="▶ К следующей главе" if linear_pilot(story_id) else "⬅️ К рукописи",
            callback_data=f"ll_manuscript_review:{story_id}",
        )])
    await callback.message.answer(
        "✅ Глава утверждена." if chapter.approved else (
            "Текст подходит? Утверди главу, чтобы перейти дальше."
            if linear_pilot(story_id) else "Проверьте текст перед утверждением."
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_chapter_approve:"))
async def approve_one_chapter(callback: CallbackQuery) -> None:
    ids = _parse(callback, 2)
    if ids is None or callback.message is None:
        await callback.answer("Неверная глава", show_alert=True)
        return
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    story_id, index = ids

    def transform(manuscript: StoryManuscript, draft: StoryDraft) -> StoryManuscript:
        if draft.graph is None:
            raise ValueError("Missing outline")
        nodes = sorted(draft.graph.nodes, key=lambda item: item.order)
        if index >= len(nodes):
            raise ValueError("Unknown chapter")
        if any(chapter.scene_id == nodes[index].id and chapter.approved for chapter in manuscript.chapters):
            return manuscript
        return approve_chapter(manuscript, nodes[index].id, True)

    try:
        await mutate_owned_manuscript(
            story_id=story_id, owner_id=callback.from_user.id,
            transform=transform,
        )
    except HTTPException:
        await callback.answer("Утверждение недоступно", show_alert=True)
        return
    if linear_pilot(story_id):
        await refresh_pilot_manuscript(callback, story_id)
        return
    await callback.message.answer(
        "✅ Глава утверждена. Вернитесь к проверке всей рукописи.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="📖 Проверить рукопись",
                callback_data=f"ll_manuscript_review:{story_id}",
            ),
        ]]),
    )
    await callback.answer()


def approve_complete_manuscript(
    manuscript: StoryManuscript, draft: StoryDraft,
) -> StoryManuscript:
    if draft.graph is None or not draft.graph.nodes:
        raise ValueError("Story outline is missing")
    if manuscript.hero_name != draft.hero:
        raise ValueError("Manuscript hero mismatch")
    report = manuscript_review(manuscript, draft.graph)
    if any(report[key] for key in (
        "missing_scenes", "unexpected_scenes", "unapproved_scenes",
    )):
        raise PermissionError("Every planned chapter must be approved")
    if not manuscript.chapters:
        raise PermissionError("No chapters written")
    return manuscript.model_copy(update={"parent_approved": True})


@router.callback_query(F.data.startswith("ll_manuscript_final:"))
async def approve_final(callback: CallbackQuery) -> None:
    ids = _parse(callback, 1)
    if ids is None or callback.message is None:
        await callback.answer("Неверная книга", show_alert=True)
        return
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        await mutate_owned_manuscript(
            story_id=ids[0], owner_id=callback.from_user.id,
            transform=approve_complete_manuscript,
        )
    except HTTPException:
        await callback.answer(
            "Сначала проверьте и утвердите все главы", show_alert=True,
        )
        return
    if linear_pilot(ids[0]):
        await callback.message.answer(
            "✅ Рукопись утверждена.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="▶ К иллюстрациям", callback_data=f"ll_art_ready:{ids[0]}"),
            ]]),
        )
        await callback.answer()
        return
    await callback.message.answer(
        "✅ Рукопись утверждена. Иллюстрации и выпуск PDF "
        "проверяются отдельно.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="📖 Читать рукопись",
                callback_data=f"ll_manuscript_review:{ids[0]}",
            )],
            [InlineKeyboardButton(
                text="📊 Производство книги",
                callback_data=f"ll_checkpoint:{ids[0]}",
            )],
        ]),
    )
    await callback.answer()
