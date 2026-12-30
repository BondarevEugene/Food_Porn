"""Test keyboards at the same handlers that Telegram clients use."""
from types import SimpleNamespace
from unicodedata import category
from unittest.mock import AsyncMock

import pytest
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_kids_menu import callback

from app.bot.handlers import menu as flow
from app.bot.menu_customer_ui import completed_order_keyboard
from app.database.models import Base, Customer, ItemCategory, Language
from app.database.repositories import MenuRepository
from app.services.button_icons import DISH_ICONS, FORMAT_ICONS, KIDS_WORLD_ICONS, with_icon
from app.services.kids_menu import THEMES


def buttons(markup):
    result = [button for row in markup.inline_keyboard for button in row]
    assert result
    assert all(category(button.text[0]).startswith("S") for button in result)
    assert all(len(button.callback_data.encode()) <= 64 for button in result)
    return result


@pytest.mark.parametrize("lang", ["ru", "uk", "en"])
@pytest.mark.asyncio
async def test_kids_keyboard_contract(tmp_path, monkeypatch, lang):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'icons.sqlite'}")
    async with engine.begin() as con:
        await con.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    uid = 54
    async with factory() as session:
        customer = Customer(telegram_user_id=uid, name="Parent", phone="+380000000000",
                            language=Language(lang),country="UA",city="Kyiv")
        session.add(customer)
        await session.commit()
        repo=MenuRepository(session)
        menu=await repo.create(customer,meal_period="full_day",visual_style="kids_mage")
        mid=menu.id
        await repo.add_item(menu_id=mid,category=ItemCategory.MAIN,position=1,title="Омлет")
    answer, edit, ack = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(Message,"answer",answer)
    monkeypatch.setattr(Message,"edit_text",edit)
    monkeypatch.setattr(CallbackQuery,"answer",ack)
    click=callback(uid)
    state=SimpleNamespace(set_state=AsyncMock(),update_data=AsyncMock())
    try:
        assert set(KIDS_WORLD_ICONS)==set(THEMES)
        worlds=buttons(flow._kids_worlds(lang))
        for b,theme in zip(worlds[:-1],THEMES,strict=True):
            assert b.text.startswith(KIDS_WORLD_ICONS[theme])
            assert b.callback_data == f"kids_new:{theme}"
        edited=buttons(flow._kids_worlds(lang,mid))
        assert all(flow.MenuAction.unpack(b.callback_data).category==theme for b,theme in zip(edited[:-1],THEMES,strict=True))
        assert buttons(flow._kids_name_prompt(lang,mid)[1])[0].text.startswith("⏭")
        await flow.show_menu_edit_options(click,flow.MenuAction(action="menu_more",menu_id=mid),factory)
        items=buttons(answer.await_args.kwargs["reply_markup"])
        assert [flow.MenuAction.unpack(b.callback_data).action for b in items] == [
            "bulk_items","kids_choose_theme","kids_name","choose_format","menu_dashboard"]
        assert [b.text.split()[0] for b in items]==["🍽️","🌍","✍️","📄","⬅️"]
        await flow.prompt_menu_plan(click,flow.MenuAction(action="bulk_items",menu_id=mid),state,factory)
        assert buttons(edit.await_args.kwargs["reply_markup"])[0].text.startswith("⬅")
        await flow.pick_item_category(click,flow.MenuAction(action="pick_category",menu_id=mid),factory)
        for b in buttons(edit.await_args.kwargs["reply_markup"])[:-1]:
            assert b.text.startswith(DISH_ICONS[flow.MenuAction.unpack(b.callback_data).category])
        await flow.review_or_choose_format(click,flow.MenuAction(action="choose_format",menu_id=mid),factory)
        for b in buttons(answer.await_args.kwargs["reply_markup"])[:-1]:
            assert b.text.startswith(FORMAT_ICONS[flow.MenuAction.unpack(b.callback_data).category])
        await flow.review_or_choose_format(click,flow.MenuAction(action="set_format",menu_id=mid,category="a4"),factory)
        review=buttons(answer.await_args.kwargs["reply_markup"])
        assert review[0].text.startswith("✅")
        assert flow.MenuAction.unpack(review[0].callback_data).action=="approve_order"
        completed=buttons(completed_order_keyboard(mid,lang,kids=True))
        assert not any("looks:save" in b.callback_data for b in completed)
        assert any("looks:save" in b.callback_data for b in buttons(completed_order_keyboard(mid,lang)))
    finally:
        await engine.dispose()


def test_managed_labels_have_fallback_but_no_duplicate_icon():
    assert with_icon("  Меню ", "🍽") == "🍽 Меню"
    assert with_icon("🍝 Меню", "🍽") == "🍝 Меню"
    assert with_icon("📱 Телефон", "📱") == "📱 Телефон"
