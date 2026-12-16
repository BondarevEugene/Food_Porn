from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot.menu_customer_ui import completed_order_keyboard
from app.database.models import MenuStatus
from app.services.menu_premium import progress_text
from app.services.menu_studio import MenuStudio


@pytest.mark.parametrize("language", ["ru", "uk", "en"])
@pytest.mark.parametrize("stage", ["ready", "checkout_unavailable", "completed", "failed", "personal_look"])
def test_customer_progress_terminal_states(language, stage):
    text = progress_text(language, stage)
    assert text
    if stage in {"ready", "checkout_unavailable", "completed"}:
        assert "■■■■■" in text
    if stage == "failed":
        assert "■■■■■" not in text


def test_completed_order_extras_navigation():
    keyboard = completed_order_keyboard(150, "en")
    actions = [button.callback_data for row in keyboard.inline_keyboard for button in row]
    assert "menu:recipe_library:150:" in actions
    assert "menu:rate_order:150:" in actions


@pytest.mark.asyncio
async def test_rating_rejects_invalid_score():
    session = AsyncMock()
    with pytest.raises(ValueError, match="Invalid rating"):
        await MenuStudio(session).rate(SimpleNamespace(id=1), 150, 6)
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_saved_recipe_requires_owned_completed_order():
    session = AsyncMock()
    session.get.side_effect = [
        SimpleNamespace(menu_id=150, recipe="Cook", title="Soup"),
        SimpleNamespace(customer_id=2, is_paid=True, status=MenuStatus.COMPLETED),
    ]
    with pytest.raises(ValueError, match="Order unavailable"):
        await MenuStudio(session).recipe(SimpleNamespace(id=1), 5)


@pytest.mark.asyncio
async def test_reuse_requires_saved_collection_entry():
    session = AsyncMock()
    session.get.return_value = None
    with pytest.raises(ValueError, match="Collection entry unavailable"):
        await MenuStudio(session).reuse_looks(SimpleNamespace(id=1), 150, 151)
    session.commit.assert_not_awaited()
