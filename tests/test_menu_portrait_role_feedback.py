from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import BadRequestError

from app.bot.handlers import menu as handlers
from app.database.models import MenuStatus
from app.services.image_generation import ImageGenerationService, PortraitInputRejected
from app.services.menu_portrait_guard import MenuPortraitInputRejected, rejected_portrait_role


def test_replaced_other_photo_does_not_reopen_rejected_input():
    m = SimpleNamespace(id=140, cover_photo_path="cover.jpg", spread_photo_path="spread.jpg",
                        cover_telegram_file_id="cover1", spread_telegram_file_id="spread1")
    m.error_message = str(MenuPortraitInputRejected(m, "spread"))
    assert rejected_portrait_role(m) == "spread"
    m.cover_telegram_file_id = "cover2"
    m.spread_photo_path = "restored.jpg"
    assert rejected_portrait_role(m) == "spread"
    m.spread_telegram_file_id = "spread2"
    assert rejected_portrait_role(m) is None


@pytest.mark.parametrize("error_code,expected", [
    ("moderation_blocked", PortraitInputRejected),
    ("invalid_parameter", BadRequestError),
])
async def test_provider_rejection_is_typed_without_retry(tmp_path, error_code, expected):
    service = object.__new__(ImageGenerationService)
    service.settings = SimpleNamespace(use_mock_images=False, openai_image_model="stub",
                                      openai_image_size="1024x1024", openai_image_quality="medium")
    req = httpx.Request("POST", "https://api.openai.com/v1/images/edits")
    body = {"error": {"message": "rejected", "code": error_code}}
    exc = BadRequestError("rejected", response=httpx.Response(400, request=req), body=body)
    edit = AsyncMock(side_effect=exc)
    service.openai_client = SimpleNamespace(images=SimpleNamespace(edit=edit))
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"stub")
    with pytest.raises(expected):
        await service.edit_portrait(photo, "fixture", tmp_path / "out.jpg", role="spread")
    edit.assert_awaited_once()
    assert not (tmp_path / "out.jpg").exists()


async def test_same_rejected_spread_offers_replacement_and_does_not_queue(monkeypatch):
    menu = SimpleNamespace(id=140, visual_style="light", status=MenuStatus.FAILED,
                          cover_photo_path="a.jpg", spread_photo_path="b.jpg",
                          customer=SimpleNamespace(telegram_user_id=42, language="ru"))
    menu.error_message = str(MenuPortraitInputRejected(menu, "spread"))
    repo = SimpleNamespace(get=AsyncMock(return_value=menu), set_status=AsyncMock())
    monkeypatch.setattr(handlers, "MenuRepository", lambda *_: repo)
    callback = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock(),
                               message=SimpleNamespace(answer=AsyncMock()))
    worker = SimpleNamespace(submit=AsyncMock())
    await handlers.confirm_generation(
        callback, handlers.MenuAction(action="generate", menu_id=140),
        AsyncMock(), lambda: AsyncMock(), worker,
    )
    message = callback.message.answer.await_args
    button = message.kwargs["reply_markup"].inline_keyboard[0][0]
    assert "разворота" in message.args[0]
    assert handlers.MenuAction.unpack(button.callback_data).action == "req_spread"
    worker.submit.assert_not_awaited()
    repo.set_status.assert_not_awaited()
