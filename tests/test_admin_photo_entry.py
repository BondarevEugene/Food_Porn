"""Admin inline navigation must also work below a Telegram photo."""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, InaccessibleMessage, Message, PhotoSize, User

from app.bot.handlers import admin

USER = User(id=42, is_bot=False, first_name="Operator")
CHAT = Chat(id=42, type="private")


@pytest.mark.asyncio
@pytest.mark.parametrize("photo,method", [(True, SendMessage), (False, EditMessageText)])
async def test_admin_callback_supports_existing_photo_and_text_menus(monkeypatch, photo, method):
    bot = AsyncMock()
    update = Message(
        message_id=123, chat=CHAT, date=datetime.now(UTC),
        **({"caption": "Меню", "photo": [PhotoSize(file_id="demo", file_unique_id="demo", width=10, height=10)]}
           if photo else {"text": "Панель"}),
    ).as_(bot)
    callback = CallbackQuery(
        id="test", from_user=USER, chat_instance="private", data="admin_home", message=update,
    ).as_(bot)
    monkeypatch.setattr(admin, "summary_text", AsyncMock(return_value="Mini CRM test"))
    monkeypatch.setattr(admin, "issue_crm_login_url", AsyncMock(return_value=None))
    monkeypatch.setattr(admin, "get_settings", lambda: SimpleNamespace(miniapp_url="https://example.org/miniapp"))
    state = AsyncMock()

    await admin.admin_home_callback(callback, state)

    state.clear.assert_awaited_once()
    assert bot.await_count == 2
    sent = bot.await_args.args[0]
    assert isinstance(sent, method)
    assert sent.text == "Mini CRM test"
    assert sent.chat_id == CHAT.id
    buttons = [button for row in sent.reply_markup.inline_keyboard for button in row]
    assert any(button.web_app and button.web_app.url == "https://example.org/crm" for button in buttons)
    assert any(button.callback_data == "crm_secure_login" for button in buttons)


@pytest.mark.asyncio
async def test_admin_callback_for_inaccessible_message_points_to_private_command(monkeypatch):
    issue = AsyncMock()
    monkeypatch.setattr(admin, "issue_crm_login_url", issue)
    callback = SimpleNamespace(
        message=InaccessibleMessage(chat=CHAT, message_id=123, date=0),
        from_user=USER, answer=AsyncMock(),
    )
    await admin.admin_home_callback(callback, AsyncMock())
    assert "/admin" in callback.answer.await_args.args[0]
    assert callback.answer.await_args.kwargs["show_alert"]
    issue.assert_not_awaited()
