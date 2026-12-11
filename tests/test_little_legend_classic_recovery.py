"""Exercise the exact blocked Telegram path and keep the source draft intact."""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import MetaData, insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend_guided as guided
from app.bot.handlers import little_legend_outline as outline
from app.little_legend import router as story_api
from app.little_legend.book_budget_store import book_budgets
from app.little_legend.router import StoryDraft, stories
from app.little_legend.story_modes import ClassicSource, StoryEntry, StoryMode


@pytest.mark.asyncio
async def test_blocked_classic_opens_original_intake_without_reentering_hero(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'classic.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    for module in (outline, guided, story_api):
        monkeypatch.setattr(module, "async_session_maker", factory)
    for module in (outline, guided):
        monkeypatch.setattr(module, "selected_language", AsyncMock(return_value="ru"))
    monkeypatch.delenv("LITTLE_LEGEND_BOOK_AI_BUDGET_MICRO_USD", raising=False)
    draft = StoryDraft(
        hero="Мира",
        entry=StoryEntry(
            mode=StoryMode.CLASSIC,
            classic=ClassicSource(title="Старая сказка", original_hero="Робин", child_hero="Мира"),
            photo_reference_ids=["private-file-reference"], photo_consent_confirmed=True,
        ),
    )
    data = {}
    state = SimpleNamespace(
        set_state=AsyncMock(), clear=AsyncMock(side_effect=data.clear),
        update_data=AsyncMock(side_effect=lambda **updates: data.update(updates)),
        get_data=AsyncMock(side_effect=lambda: dict(data)),
    )
    user = SimpleNamespace(id=73)
    message = SimpleNamespace(chat=SimpleNamespace(type="private"), from_user=user, answer=AsyncMock())
    callback = SimpleNamespace(from_user=user, message=message, answer=AsyncMock(), data="ll_outline:1")
    try:
        metadata = MetaData()
        stories.to_metadata(metadata)
        book_budgets.to_metadata(metadata)
        async with engine.begin() as conn:
            await conn.run_sync(metadata.create_all)
        async with factory.begin() as session:
            await session.execute(insert(stories).values(
                id=1, owner_id=73, title=draft.title, hero=draft.hero,
                data=draft.model_dump_json(), updated_at=datetime.now(UTC),
            ))

        await outline.show_outline(callback)
        response = message.answer.await_args
        buttons = response.kwargs["reply_markup"].inline_keyboard
        assert "права на эту версию сказки не проверены" in response.args[0]
        assert [row[0].callback_data for row in buttons] == ["ll_outline_original:1", "ll_book:1"]
        callback.data = buttons[0][0].callback_data
        user.id = 74
        await guided.start_original_from_classic(callback, state)
        assert callback.answer.await_args.args == ("Книга не найдена.",)
        state.clear.assert_not_awaited()
        user.id = 73
        await guided.start_original_from_classic(callback, state)
        state.set_state.assert_awaited_with(guided.BookIntake.characters)
        assert data == {"mode": StoryMode.BRIEF, "hero": "Мира"}

        message.text = "Кот и мастер"
        await guided.receive_characters(message, state)
        message.text = "Мира подаёт знакомый сигнал, чтобы мастер остановил поезд"
        await guided.receive_events(message, state)
        await guided.skip_moral(callback, state)
        await guided.skip_photos(callback, state)
        await guided.save_intake(callback, state)
        assert "Черновик #2 сохранён" in message.answer.await_args.args[0]

        async with factory() as session:
            raw = (await session.scalars(select(stories.c.data).order_by(stories.c.id))).all()
        assert len(raw) == 2
        assert StoryDraft.model_validate_json(raw[0]) == draft
        original = StoryDraft.model_validate_json(raw[1])
        assert original.hero == "Мира"
        assert original.entry.mode == StoryMode.BRIEF
        assert original.entry.classic is None
        assert not original.entry.photo_reference_ids
        assert not original.entry.photo_consent_confirmed
        assert not original.outline_approved
        assert original.graph is not None and original.parent_sketch is not None
    finally:
        await engine.dispose()


@pytest.mark.parametrize("language,label", [
    ("ru", "Создать свою сказку"),
    ("uk", "Створити власну казку"),
    ("en", "Create an original story"),
])
def test_blocked_outline_localizes_primary_action(language, label):
    rows = outline._keyboard(1, approvable=True, classic_blocked=True, lang=language).inline_keyboard
    assert label in rows[0][0].text
    assert rows[0][0].callback_data == "ll_outline_original:1"
    assert all(not row[0].callback_data.startswith("ll_outline_approve:") for row in rows)
