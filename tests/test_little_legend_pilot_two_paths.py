"""Pilot customer route, durable next step and original classic synopsis."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import MetaData, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend_pilot_flow as flow
from app.little_legend import pilot_intake
from app.little_legend.book_budget_store import book_budgets
from app.little_legend.pilot_language import preferences, read_pilot_language
from app.little_legend.router import StoryDraft, stories
from app.little_legend.story_modes import StoryMode
from app.little_legend.writer_queue_store import writer_jobs


def messenger(owner=70):
    user = SimpleNamespace(id=owner)
    return SimpleNamespace(chat=SimpleNamespace(id=owner, type="private"), from_user=user, answer=AsyncMock())


def callback(message, data):
    return SimpleNamespace(message=message, from_user=message.from_user, data=data, answer=AsyncMock(),
                           bot=SimpleNamespace(set_my_commands=AsyncMock()))


def test_home_has_exactly_two_new_book_paths():
    title, buttons = flow.home("ru")
    assert "сделаем" in title
    choices = [b for row in buttons.inline_keyboard for b in row if b.callback_data.startswith("llp:")]
    assert [(b.text, b.callback_data) for b in choices] == [
        ("Книга по классике", "llp:classic"), ("Моя история", "llp:original"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["classic", "original"])
async def test_both_paths_resume_from_database_and_create_one_book(monkeypatch, mode, tmp_path):
    monkeypatch.setenv("APP_ENV", "pilot")
    path = f"sqlite+aiosqlite:///{tmp_path / 'story.db'}"
    engine = create_async_engine(path)
    schema = MetaData()
    for table in (stories, book_budgets, pilot_intake.intakes, preferences, writer_jobs):
        table.to_metadata(schema)
    async with engine.begin() as connection:
        await connection.run_sync(schema.create_all)
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(flow, "async_session_maker", factory)
    message = messenger()
    await flow.choose(callback(message, f"llp:{mode}"))
    async with factory() as session:
        key, draft = await pilot_intake.load(session, 70)
    if mode == "classic":
        assert draft.step == "source"
        await flow.action(callback(message, f"llp:{key}:lion"))  # Obsolete catalogue keyboard is inert.
        assert "напиши своё название" in message.answer.await_args.args[0]
        assert message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].text == "Показать список"
        message.text = "Лев и мышь"
        await flow.receive_answer(message)
        assert "Нашёл сказку" in message.answer.await_args.args[0]
    message.text = "Мира"
    await flow.receive_answer(message)
    expected = "secret" if mode == "classic" else "idea"
    # Same database after shutting down all connections, no workflow/FSM state
    # carried from the first instance. A different user must see a clean menu.
    await engine.dispose()
    engine = create_async_engine(path)
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(flow, "async_session_maker", factory)
    resumed = messenger()
    try:
        async with factory() as session:
            persisted_key, draft = await pilot_intake.load(session, 70)
            assert (persisted_key, draft.step, draft.hero) == (key, expected, "Мира")
            assert await pilot_intake.load(session, 71) is None
        await flow.start(resumed)
        assert "черновик" in resumed.answer.await_args.args[0]
        assert resumed.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "llp_resume"
        await flow.resume_draft(callback(resumed, "llp_resume"))
        assert resumed.answer.await_args.args[0] == flow.prompt(key, draft)[0]
        await flow.choose(callback(resumed, "llp:classic" if mode == "original" else "llp:original"))
        # Old buttons cannot overwrite the saved branch.
        async with factory() as session:
            assert (await pilot_intake.load(session, 70))[1].mode == mode
        if mode == "original":
            resumed.text = "Мира собирает друзей и находит путь к маяку."
            await flow.receive_answer(resumed)
        resumed.text = "дважды стучит по стеклу, чтобы позвать сову"
        await flow.receive_answer(resumed)
        await flow.action(callback(messenger(71), f"llp:{key}:save"))
        await flow.action(callback(resumed, f"llp:{key}:save"))
        assert resumed.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data.startswith(
            "ll_outline_approve:"
        )
        await flow.action(callback(resumed, f"llp:{key}:save"))
        assert [row[0].callback_data for row in resumed.answer.await_args.kwargs["reply_markup"].inline_keyboard] == [
            "llp:classic", "llp:original", "ll_books", "ll_book:1",
        ]
        async with factory() as session:
            assert await pilot_intake.load(session, 70) is None
            assert await session.scalar(select(func.count()).select_from(stories)) == 1
            assert await session.scalar(select(func.count()).select_from(writer_jobs)) == 0
            raw = await session.scalar(select(stories.c.data).where(stories.c.owner_id == 70))
            saved = StoryDraft.model_validate_json(raw)
            assert not saved.outline_approved and not saved.text_ai_consent.active
            assert saved.parent_sketch.hero_secret.funny_habit == resumed.text
            assert saved.entry.mode == (StoryMode.CLASSIC if mode == "classic" else StoryMode.BRIEF)
            assert len(saved.graph.nodes) == 3
            if mode == "classic":
                assert saved.entry.classic.public_domain_verified
                assert "gutenberg.org" in saved.entry.classic.verification_note
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_existing_ukrainian_draft_uses_new_russian_default_and_never_loses_answers(monkeypatch, tmp_path):
    local = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'locale.db'}")
    schema = MetaData()
    for table in (stories, pilot_intake.intakes, preferences):
        table.to_metadata(schema)
    new_factory = async_sessionmaker(local)
    monkeypatch.setattr(flow, "async_session_maker", new_factory)
    try:
        async with local.begin() as connection:
            await connection.run_sync(schema.create_all)
        draft = pilot_intake.Intake(mode="original", step="idea", hero="Мира", lang="uk")
        async with new_factory.begin() as session:
            key, _ = await pilot_intake.open_intake(session, 70, draft)
        message = messenger()
        await flow.start(message)
        await flow.resume_draft(callback(message, "llp_resume"))
        assert message.answer.await_args.args[0].startswith("Черновик · 2/4\n\nЧто должно случиться?")
        change = callback(message, "llplang:uk")
        await flow.apply_language(change)
        assert message.answer.await_args.args[0].startswith("Чернетка · 2/4\n\nЩо має статися?")
        commands = change.bot.set_my_commands.await_args.args[0]
        assert commands[0].description == "Головне меню"
        await flow.start(message)
        await flow.resume_draft(callback(message, "llp_resume"))
        assert message.answer.await_args.args[0].startswith("Чернетка · 2/4\n\nЩо має статися?")
        async with new_factory() as session:
            assert await pilot_intake.load(session, 70) == (key, draft)
            assert await read_pilot_language(session, 70) == "uk"
            assert await read_pilot_language(session, 71) == "ru"
    finally:
        await local.dispose()
