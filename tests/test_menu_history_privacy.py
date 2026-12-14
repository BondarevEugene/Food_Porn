from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User

from app.bot.handlers import menu
from app.database.models import MenuStatus


def update_message(chat_type: str, user_id: int = 42) -> Message:
    return Message(
        message_id=10, date=datetime.now(UTC), chat=Chat(id=user_id, type=chat_type),
        from_user=User(id=user_id, is_bot=False, first_name="Client", language_code="ru"),
        text="/history",
    )


def callback_for(message: Message | None, user_id: int = 42) -> CallbackQuery:
    return CallbackQuery(
        id="test", from_user=User(id=user_id, is_bot=False, first_name="Client", language_code="ru"),
        chat_instance="test", message=message,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
async def test_history_command_never_loads_orders_outside_private_chat(monkeypatch, chat_type):
    reply = AsyncMock()
    monkeypatch.setattr(Message, "answer", reply)
    session_factory = Mock()
    await menu.history_command(update_message(chat_type), session_factory)
    session_factory.assert_not_called()
    reply.assert_awaited_once_with("Откройте историю заказов в личном чате с ботом.")


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_type", ["supergroup", None])
async def test_history_and_order_card_callbacks_block_nonprivate_messages(monkeypatch, chat_type):
    reply = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", reply)
    session_factory = Mock()
    callback = callback_for(update_message(chat_type) if chat_type else None)
    state = SimpleNamespace(set_state=AsyncMock())
    await menu.history_callback(callback, session_factory)
    await menu.view_dashboard(callback, menu.MenuAction(action="view", menu_id=145), state, session_factory)
    assert reply.await_count == 2
    assert all(call.kwargs.get("show_alert") for call in reply.await_args_list)
    session_factory.assert_not_called()
    state.set_state.assert_not_called()


@pytest.mark.asyncio
async def test_private_history_uses_telegram_owner_and_lists_only_their_sets(monkeypatch):
    reply = AsyncMock()
    acknowledge = AsyncMock()
    monkeypatch.setattr(Message, "answer", reply)
    monkeypatch.setattr(CallbackQuery, "answer", acknowledge)
    session = object()
    manager = AsyncMock()
    manager.__aenter__.return_value = session
    session_factory = Mock(return_value=manager)
    customer = AsyncMock(return_value=SimpleNamespace(id=7))
    monkeypatch.setattr(menu, "current_customer", customer)
    recent = AsyncMock(return_value=[
        SimpleNamespace(id=145, status=MenuStatus.COMPLETED, created_at=datetime.now(UTC)),
    ])
    monkeypatch.setattr(menu.MenuRepository, "recent_for_customer", recent)
    await menu.history_callback(callback_for(update_message("private", user_id=42)), session_factory)
    customer.assert_awaited_once_with(session, 42)
    recent.assert_awaited_once_with(7, limit=10)
    assert "Сет #145" in reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0].text


@pytest.mark.asyncio
async def test_private_order_card_rejects_a_different_telegram_owner(monkeypatch):
    answer = AsyncMock()
    edit = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    monkeypatch.setattr(Message, "edit_text", edit)
    manager = AsyncMock()
    session_factory = Mock(return_value=manager)
    read = AsyncMock(return_value=SimpleNamespace(customer=SimpleNamespace(telegram_user_id=99)))
    monkeypatch.setattr(menu.MenuRepository, "get", read)
    await menu.view_dashboard(
        callback_for(update_message("private")),
        menu.MenuAction(action="view", menu_id=145),
        SimpleNamespace(set_state=AsyncMock()),
        session_factory,
    )
    answer.assert_awaited_once_with("Сет не найден.", show_alert=True)
    edit.assert_not_awaited()
