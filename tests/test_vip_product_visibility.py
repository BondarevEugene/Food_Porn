from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import config
from app.bot.handlers import start
from app.database import session as db_session
from app.database.models import AppSetting, Customer
from app.services import settings_service


@pytest.fixture(autouse=True)
def isolated_product_availability():
    """This suite exercises the real DB-backed visibility check."""


@pytest.mark.asyncio
async def test_vip_visibility_in_home_and_direct_menu_gift_entries(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(AppSetting.__table__.create)
        await conn.run_sync(Customer.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = config.Settings(_env_file=None, admin_telegram_ids=[9], default_vip_users=[])
    monkeypatch.setattr(start, "get_settings", lambda: settings)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(start, "async_session_maker", factory)
    monkeypatch.setattr(db_session, "async_session_maker", factory)
    async with factory() as session:
        for key, value in {
            "vip_usernames": "@VipPerson",
            "paid_test_telegram_ids": "9",
            "product_availability_menu": "off",
            "product_availability_gift": "test",
        }.items():
            await settings_service.set_setting(session, key, value)

    menu_entry = "prod_food_porn"
    gift_entry = "prod_manifestation"
    promo = AsyncMock()
    monkeypatch.setattr(start, "start_wallpaper_from_start", promo)

    def state():
        return SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "en"}), update_data=AsyncMock())

    for actor, expected_menu, expected_gift in [
        (SimpleNamespace(id=7, username="vipPERSON"), True, True),
        (SimpleNamespace(id=8, username="visitor"), False, False),
        (SimpleNamespace(id=9, username="owner"), False, True),
    ]:
        keyboard = await start.get_user_products_menu_keyboard(actor, "en")
        actions = {entry.callback_data for row in keyboard.inline_keyboard for entry in row}
        assert (menu_entry in actions) is expected_menu
        assert (gift_entry in actions) is expected_gift

        menu = SimpleNamespace(from_user=actor, answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()))
        await start.start_food_porn_flow(menu, state())
        assert menu.message.answer.await_count == expected_menu
        assert menu.answer.await_args.kwargs.get("show_alert", False) is not expected_menu
        if expected_menu:
            assert "contact" in menu.message.answer.await_args.args[0]

        gift = SimpleNamespace(from_user=actor, answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()))
        promo.reset_mock()
        await start.start_manifestation_flow(gift, state())
        assert promo.await_count == expected_gift
        assert gift.answer.await_args.kwargs.get("show_alert", False) is not expected_gift

    await engine.dispose()
