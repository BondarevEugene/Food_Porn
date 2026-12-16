import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot.menu_customer_ui import completed_order_keyboard
from app.database.models import MenuStatus
from app.services import menu_studio
from app.services.menu_studio import MenuStudio


def test_studio_actions_are_explicit():
    keyboard = completed_order_keyboard(150, "en")
    actions = [button.callback_data for row in keyboard.inline_keyboard for button in row]
    assert "menu:repeat_order:150:" in actions
    assert "studio:favorites:save:150" in actions
    assert "studio:looks:save:150" in actions


@pytest.mark.asyncio
async def test_studio_rejects_foreign_order():
    session = AsyncMock()
    session.get.return_value = SimpleNamespace(
        customer_id=2, is_paid=True, status=MenuStatus.COMPLETED,
    )
    with pytest.raises(ValueError, match="Order unavailable"):
        await MenuStudio(session).order(SimpleNamespace(id=1), 150)


@pytest.mark.asyncio
async def test_portrait_collection_rejects_files_outside_order(tmp_path, monkeypatch):
    monkeypatch.setattr(menu_studio, "get_settings", lambda: SimpleNamespace(uploads_dir=tmp_path))
    folder = tmp_path / "150"
    folder.mkdir()
    approved = folder / "cover.jpg"
    approved.write_bytes(b"portrait")
    foreign = tmp_path / "foreign.jpg"
    foreign.write_bytes(b"foreign")
    review = {"approved": True, "selected": {"cover": str(approved), "spread": str(foreign)},
              "variants": {"cover": [str(approved)], "spread": [str(foreign)]}}
    session = AsyncMock()
    session.get.side_effect = [
        SimpleNamespace(customer_id=1, is_paid=True, status=MenuStatus.COMPLETED),
        SimpleNamespace(value=json.dumps({"review": review})),
    ]
    assert await MenuStudio(session).portraits(SimpleNamespace(id=1), 150) == [approved.resolve()]
