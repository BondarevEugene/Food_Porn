from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot.handlers import little_legend_illustrations as ui
from app.crm.little_legend_diagnostics import Stage


@pytest.mark.asyncio
async def test_bookcheck_returns_only_owner_scoped_status(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("LL_PILOT_COVER_STORY_ID", "2")
    fake_session = object()

    @asynccontextmanager
    async def session():
        yield fake_session

    lookup = AsyncMock(return_value={
        "first_blocker": "PDF",
        "stages": [Stage("PDF", "error", "Проверьте сборку.")],
    })
    monkeypatch.setattr(ui, "async_session_maker", session)
    monkeypatch.setattr(ui, "load_book_diagnostics", lookup)
    message = SimpleNamespace(chat=SimpleNamespace(type="private"),
                              from_user=SimpleNamespace(id=77), answer=AsyncMock())
    command = SimpleNamespace(args="2")
    await ui.check_book_status(message, command)
    lookup.assert_awaited_once_with(fake_session, 2, owner_id=77, pilot=True)
    reply = message.answer.await_args.args[0]
    assert "Книга №2" in reply and "❌ PDF:" in reply
    lookup.return_value = None
    await ui.check_book_status(message, command)
    assert message.answer.await_args.args[0] == "Книга не найдена."


@pytest.mark.asyncio
async def test_bookcheck_never_reads_group_or_production_and_rejects_bad_id(monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(ui, "load_book_diagnostics", lookup)
    message = SimpleNamespace(chat=SimpleNamespace(type="private"),
                              from_user=SimpleNamespace(id=77), answer=AsyncMock())
    monkeypatch.setenv("APP_ENV", "production")
    await ui.check_book_status(message, SimpleNamespace(args="2"))
    message.answer.assert_not_awaited()
    monkeypatch.setenv("APP_ENV", "pilot")
    message.chat.type = "group"
    await ui.check_book_status(message, SimpleNamespace(args="2"))
    message.answer.assert_not_awaited()
    message.chat.type = "private"
    await ui.check_book_status(message, SimpleNamespace(args="2xyz"))
    assert "/bookcheck 2" in message.answer.await_args.args[0]
    lookup.assert_not_called()
