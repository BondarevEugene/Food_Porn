"""Walk the actual Telegram callbacks on an isolated database, no providers."""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from fastapi import HTTPException
from sqlalchemy import MetaData, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend as books
from app.bot.handlers import little_legend_editorial as editorial
from app.bot.handlers import little_legend_illustrations as art
from app.bot.handlers import little_legend_manuscript as review
from app.bot.handlers import little_legend_outline as outline
from app.bot.handlers import little_legend_pilot_flow as entry
from app.bot.handlers import little_legend_writer_start as writer
from app.little_legend import (
    manuscript_repository,
    pilot_language,
    sketch_enqueue,
    writer_queue_status,
)
from app.little_legend.book_budget_store import book_budgets
from app.little_legend.illustration_queue_store import IllustrationJob
from app.little_legend.owned_production import OwnedProduction
from app.little_legend.pilot_intake import intakes, saved_intakes
from app.little_legend.pilot_language import preferences
from app.little_legend.release_delivery import DeliveryStatus
from app.little_legend.router import StoryDraft, stories
from app.little_legend.story_writer import ChapterDraft, StoryManuscript
from app.little_legend.writer_queue_store import writer_jobs


def button(message, *, edited=False):
    method = message.edit_text if edited else message.answer
    return method.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["original", "classic"])
async def test_pilot_next_action_from_start_through_illustrations(monkeypatch, mode, tmp_path):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("LL_PILOT_COVER_STORY_ID", "2")
    for key, value in {
        "PROVIDER": "Test model", "LEGAL_ENTITY": "Test company", "COUNTRIES": "Ukraine",
        "RETENTION": "Test retention", "PRIVACY_URL": "https://example.com/privacy", "CONSENT_ENABLED": "true",
    }.items():
        monkeypatch.setenv(f"LL_TEXT_AI_{key}", value)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'linear.db'}")
    metadata = MetaData()
    for table in (stories, book_budgets, intakes, saved_intakes, preferences, writer_jobs):
        table.to_metadata(metadata)
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
    sessions = async_sessionmaker(engine)
    for module in (books, outline, writer, entry, review, art, editorial, manuscript_repository, pilot_language, sketch_enqueue, writer_queue_status):
        monkeypatch.setattr(module, "async_session_maker", sessions)
    monkeypatch.setattr(books, "get_release_manifest", AsyncMock(return_value=None))
    monkeypatch.setattr(books, "load_owned_production", AsyncMock(side_effect=PermissionError))
    monkeypatch.setattr(books, "little_legend_language", AsyncMock(return_value="ru"))

    user = SimpleNamespace(id=80)
    msg = SimpleNamespace(from_user=user, chat=SimpleNamespace(id=80, type="private"), answer=AsyncMock(),
                          edit_text=AsyncMock(), bot=SimpleNamespace(set_my_commands=AsyncMock()))

    async def tap(handler, action=None):
        await handler(SimpleNamespace(
            data=action or button(msg), from_user=user, message=msg, answer=AsyncMock(), bot=None,
        ))

    try:
        await entry.start(msg)
        await tap(entry.choose, f"llp:{mode}")
        if mode == "classic":
            initial_buttons = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard
            assert len(initial_buttons) == 1 and initial_buttons[0][0].text == "Показать список"
            msg.text = "Золшука"  # Adjacent swapped letters, no alternate story is picked silently.
            await entry.receive_answer(msg)
            assert "Золушка" in msg.answer.await_args.args[0]
            await tap(entry.action)
            assert "Напиши имя героя" in msg.answer.await_args.args[0]
        msg.text = "Мира"
        await entry.receive_answer(msg)
        if mode == "original":
            msg.text = "Мира находит тропу к маяку."
            await entry.receive_answer(msg)
        await tap(entry.action)  # Skip optional secret, then save exactly one book.
        await tap(entry.action)
        assert button(msg) == "ll_outline_approve:1"  # Saving immediately opens the plan.
        await tap(outline.approve_outline)
        assert button(msg) == "ll_hero_review:1"
        await tap(books.little_legend_hero_review)
        await tap(books.little_legend_hero_approve)
        await tap(writer.show_terms)
        await tap(writer.accept_terms)
        assert button(msg, edited=True) == "ll_text_accept:1"
        count_before_consent = msg.answer.await_count
        await tap(books.little_legend_text_accept, button(msg, edited=True))
        assert button(msg, edited=True) == "ll_writer_confirm:1"
        assert len(msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard) == 1
        assert msg.answer.await_count == count_before_consent
        # An older "read chapters" button cannot trap the owner in empty status.
        await tap(review.show_review, "ll_manuscript_review:1")
        assert button(msg) == "ll_writer_start:1"
        await tap(writer.show_writer_start)
        assert button(msg, edited=True) == "ll_writer_confirm:1"
        async with sessions() as session:
            consented = StoryDraft.model_validate_json(await session.scalar(select(stories.c.data)))
            assert consented.text_ai_consent.active
            assert await session.scalar(select(func.count()).select_from(writer_jobs)) == 0
        count_before_writer = msg.answer.await_count
        await tap(writer.confirm_writer_start, button(msg, edited=True))
        assert "от тебя пока ничего не нужно" in msg.edit_text.await_args.args[0]
        assert button(msg, edited=True) == "ll_chapter_status:1"
        assert msg.answer.await_count == count_before_writer
        await entry.start(msg)
        assert button(msg) == "llp:classic"
        await tap(books.show_little_legend_book, "ll_book:1")
        assert button(msg) == "ll_chapter_status:1"
        count_before_refresh = msg.answer.await_count
        await tap(review.refresh_chapter_status)
        assert "от тебя пока ничего не нужно" in msg.edit_text.await_args.args[0]
        assert msg.answer.await_count == count_before_refresh
        await tap(writer.confirm_writer_start, "ll_writer_confirm:1")  # A stale tap does not duplicate requests.
        await tap(books.little_legend_text_accept, "ll_text_accept:1")  # Nor does a stale consent.
        assert msg.answer.await_count == count_before_refresh
        assert button(msg, edited=True) == "ll_chapter_status:1"
        async with sessions() as session:
            draft = StoryDraft.model_validate_json(await session.scalar(select(stories.c.data)))
            assert await session.scalar(select(func.count()).select_from(writer_jobs)) == len(draft.graph.nodes)
            draft.manuscript = StoryManuscript(hero_name="Мира", chapters=[
                ChapterDraft(scene_id=n.id, text="Вымышленная глава для сквозной проверки.")
                for n in draft.graph.nodes
            ])
            await session.execute(update(stories).values(data=draft.model_dump_json()))
            await session.execute(update(writer_jobs).values(status="completed"))
            await session.commit()

        with pytest.raises(HTTPException, match="Story already has writing jobs"):
            await sketch_enqueue.enqueue_sketch_chapters(story_id=1, owner_id=80, initial_request_only=True)

        # The old waiting card can turn into the first chapter action in-place.
        await tap(review.refresh_chapter_status, "ll_chapter_status:1")
        assert msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "ll_chapter:1:0"
        await entry.start(msg)
        await tap(books.show_little_legend_book, "ll_book:1")
        await tap(review.show_review)
        for index in range(len(draft.graph.nodes)):
            action = button(msg, edited=index != 0)
            assert action == f"ll_chapter:1:{index}"
            await tap(review.show_chapter, action)
            await tap(review.approve_one_chapter)
        assert button(msg, edited=True) == "ll_manuscript_final:1"
        await tap(review.approve_final, button(msg, edited=True))
        assert button(msg) == "ll_art_ready:1"
        # Replaying an old chapter approval cannot unset the final approval.
        await tap(review.approve_one_chapter, "ll_chapter_approve:1:0")
        async with sessions() as session:
            draft = StoryDraft.model_validate_json(await session.scalar(select(stories.c.data)))
            assert draft.manuscript.parent_approved

        # Stub only the already-produced art and release storage: no provider or Telegram calls.
        completed = [
            IllustrationJob(
                job_id=f"test-art-{i}", story_id=1, owner_id=80, scene_id=chapter.scene_id,
                expected_revision=chapter.revision, estimated_cost_usd=0,
                status="completed", provider_dispatched_at=datetime.now(UTC),
            )
            for i, chapter in enumerate(draft.manuscript.chapters)
        ]
        queued = [job.model_copy(update={"status": "queued", "provider_dispatched_at": None}) for job in completed]
        list_jobs = AsyncMock(return_value=queued)
        monkeypatch.setattr(art, "list_owner_illustration_jobs", list_jobs)
        await tap(art.show_art_readiness)
        assert button(msg) == "ll_art_status:1"
        assert "От тебя пока ничего не нужно" in msg.answer.await_args.args[0]
        list_jobs.return_value = completed
        count_before_refresh = msg.answer.await_count
        await tap(art.show_art_readiness)
        assert msg.answer.await_count == count_before_refresh
        assert msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "ll_editorial:1"
        await tap(art.show_art_readiness, "ll_art_ready:1")
        assert button(msg) == "ll_editorial:1"
        await tap(editorial.show_editorial)
        await tap(editorial.accept_editorial)
        assert button(msg) == "ll_prepare:1"
        monkeypatch.setattr(books, "load_owned_production", AsyncMock(return_value=OwnedProduction(
            owner_id=80, story_id=1, title=draft.title, dedication=draft.dedication,
            graph=draft.graph, manuscript=draft.manuscript, jobs=completed, editorial_approved=True,
        )))
        await tap(editorial.show_editorial, "ll_editorial:1")  # Old buttons cannot send you back.
        assert button(msg) == "ll_prepare:1"
        monkeypatch.setattr(books, "configured_generated_art_store", object)
        monkeypatch.setattr(books, "configured_private_pdf_store", object)
        prepared = AsyncMock(return_value=SimpleNamespace(status=DeliveryStatus.READY))
        monkeypatch.setattr(books, "prepare_owned_release", prepared)
        await tap(books.prepare_little_legend_book)
        assert button(msg) == "ll_send:1"
        monkeypatch.setattr(books, "get_release_manifest", AsyncMock(return_value=prepared.return_value))
        monkeypatch.setattr(books, "AiogramPDFSender", lambda _: None)
        delivered = AsyncMock(return_value=SimpleNamespace(status=DeliveryStatus.SENT))
        monkeypatch.setattr(books, "send_owned_release", delivered)
        await tap(books.send_little_legend_book)
        delivered.assert_awaited_once()
        assert delivered.await_args.kwargs["story_id"] == 1
        assert delivered.await_args.kwargs["owner_id"] == 80
        monkeypatch.setattr(books, "get_release_manifest", AsyncMock(return_value=delivered.return_value))
        await entry.start(msg)  # Completed book can't hijack Start.
        assert [row[0].callback_data for row in msg.answer.await_args.kwargs["reply_markup"].inline_keyboard] == [
            "llp:classic", "llp:original", "ll_books",
        ]
        await tap(entry.choose, "llp:original")  # New story without deleting or sending the prior one.
        assert "Напиши имя героя" in msg.answer.await_args.args[0]
        async with sessions() as session:
            assert await session.scalar(select(func.count()).select_from(stories)) == 1
        delivered.assert_awaited_once()
    finally:
        await engine.dispose()


def test_queue_status_does_not_confuse_failure_or_waiting_with_generation():
    waiting = writer_queue_status.WriterProgress(queued=3)
    blocked = writer_queue_status.WriterProgress(queued=2, failed=1)
    finished = writer_queue_status.WriterProgress(completed=3)
    assert "от тебя пока ничего не нужно" in waiting.message()
    assert "Пишем главы" in writer_queue_status.WriterProgress(running=1).message()
    assert "Написание остановилось" in blocked.message()
    assert finished.started and not finished.active



@pytest.mark.asyncio
async def test_unchanged_status_does_not_send_more_messages(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setattr(review, "_review_response", AsyncMock(return_value=("Главы ждут запуска.", None)))
    chat = SimpleNamespace(id=80, type="private")
    edit = AsyncMock(side_effect=TelegramBadRequest(
        method=EditMessageText(chat_id=80, message_id=1, text="Главы ждут запуска."),
        message="Bad Request: message is not modified",
    ))
    msg = SimpleNamespace(chat=chat, edit_text=edit, answer=AsyncMock())
    cb = SimpleNamespace(data="ll_chapter_status:1", message=msg, from_user=SimpleNamespace(id=80), answer=AsyncMock())
    await review.refresh_chapter_status(cb)
    cb.answer.assert_awaited_once_with("Пока без изменений")
    msg.answer.assert_not_awaited()
    cb.from_user.id = 81
    msg.edit_text.reset_mock()
    await review.refresh_chapter_status(cb)
    msg.edit_text.assert_not_awaited()
