"""
==========================================================
FOOD_PORN

Module: Menu Entry Flow Tests
Layer: Quality Assurance

Responsibilities:
    - Keep the food-product entry point actionable
    - Prevent unhandled text immediately after product selection
    - Open the menu wizard from the product button
==========================================================
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import menu, start
from app.database.models import Base, Customer, Language, Menu, MenuStatus
from app.database.repositories import MenuRepository


def make_empty_menu() -> SimpleNamespace:
    return SimpleNamespace(
        id=71,
        status=MenuStatus.DRAFT,
        items=[],
        cover_photo_path=None,
        spread_photo_path=None,
    )


def callback_values(markup: object) -> list[str]:
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    ]


def test_menu_dashboard_offers_direct_bulk_input() -> None:
    callbacks = callback_values(menu.build_dashboard_kb(make_empty_menu()))

    assert callbacks[0] == menu.MenuAction(action="bulk_items", menu_id=71).pack()
    assert not any("menu_dish_methods" in value for value in callbacks)
    assert any("menu_more" in value for value in callbacks)
    assert any("requirements" in value for value in callbacks)
    assert "ignore" not in callbacks


@pytest.mark.asyncio
async def test_legacy_unavailable_generation_button_is_answered() -> None:
    callback = SimpleNamespace(answer=AsyncMock())

    await callback.answer(
        "Добавьте хотя бы одно блюдо и загрузите фото обложки и разворота.",
        show_alert=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("meal,style", [("breakfast", "light"), ("breakfast", "dark"), ("dinner", "color")])
async def test_food_product_walkthrough(monkeypatch, tmp_path, meal, style) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'menu.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(start, "async_session_maker", factory)
    user = SimpleNamespace(id=725003786)
    message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(), from_user=user)
    callback = SimpleNamespace(answer=AsyncMock(), from_user=user, message=message)
    state = SimpleNamespace(set_state=AsyncMock(), update_data=AsyncMock(), get_data=AsyncMock())

    def actions(response):
        return callback_values(response.await_args.kwargs["reply_markup"])

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add(Customer(
                telegram_user_id=user.id, language=Language.RU, name="Guest",
                phone="+380123456789", country="Ukraine", city="Kyiv",
            ))
            await session.commit()

        await start.start_food_porn_flow(callback, state)
        assert actions(message.answer) == ["menu_new:breakfast", "menu_new:dinner", "back_to_products"]
        async with factory() as session:
            assert await session.scalar(select(func.count(Menu.id))) == 0

        callback.data = f"menu_new:{meal}"
        await menu.create_meal_menu(callback, state, factory)
        choices = [menu.MenuAction.unpack(value) for value in actions(message.answer)]
        assert all(choice.action == "set_mood" for choice in choices)
        mood = next(choice for choice in choices if choice.category == "family")
        state.update_data.assert_awaited_with(menu_id=mood.menu_id)

        await menu.select_menu_mood(callback, mood, factory)
        treatments = [menu.MenuAction.unpack(value) for value in actions(message.answer)]
        assert [choice.category for choice in treatments] == ["light", "dark", "color"]
        await menu.select_menu_treatment(callback, next(choice for choice in treatments if choice.category == style), factory)
        dashboard_actions = actions(message.answer)
        primary = menu.MenuAction.unpack(dashboard_actions[0])
        assert primary.action == "bulk_items"
        assert all("choose_mood" not in value for value in dashboard_actions)
        await menu.prompt_menu_plan(callback, primary, state, factory)
        state.set_state.assert_awaited_with(menu.PremiumMenuStates.waiting_for_dish_list)
        state.get_data.return_value = state.update_data.await_args.kwargs
        message.text = "Омлет\nКофе"
        await menu.receive_dish_list(message, state, factory)
        assert menu.MenuAction.unpack(actions(message.answer)[0]).action == "req_cover"

        more = next(menu.MenuAction.unpack(value) for value in dashboard_actions if "menu_more" in value)
        await menu.show_menu_edit_options(callback, more, factory)
        assert menu.MenuAction(action="choose_mood", menu_id=mood.menu_id).pack() in actions(message.answer)
        mood.category = "festive"
        await menu.select_menu_mood(callback, mood, factory)

        async with factory() as session:
            saved = await MenuRepository(session).get(mood.menu_id, full=True)
            assert saved.meal_period == meal
            assert saved.visual_style == style
            assert saved.menu_mood == "festive"
            assert [item.title for item in saved.items] == ["Омлет", "Кофе"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_published_menu_steps_are_pinned_on_new_orders_and_paid_orders_untouched(tmp_path, monkeypatch):
    from app.services import managed_menu_steps

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'managed-menu.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    user = SimpleNamespace(id=245)
    message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(), from_user=user)
    callback = SimpleNamespace(answer=AsyncMock(), from_user=user, message=message, data="menu_new:dinner")
    state = SimpleNamespace(
        set_state=AsyncMock(), update_data=AsyncMock(), get_data=AsyncMock(), get_state=AsyncMock(),
    )
    monkeypatch.setattr(managed_menu_steps, "current_plan", lambda: managed_menu_steps.MenuPlan(
        1, ("mood", "appearance", "dishes", "cover", "spread", "review"),
        ("appearance", "mood", "cuisine", "spread", "cover", "review"),
    ))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add(Customer(
                telegram_user_id=user.id, language=Language.RU, name="Guest",
                phone="+380123456789", country="Ukraine", city="Kyiv",
            ))
            await session.commit()
        await menu.create_meal_menu(callback, state, factory)
        options = callback_values(message.answer.await_args.kwargs["reply_markup"])
        appearance = menu.MenuAction.unpack(options[0])
        assert appearance.action == "set_treatment"
        order = appearance.menu_id
        callback.data = "menu_new:breakfast"
        await menu.create_meal_menu(callback, state, factory)
        breakfast_options = callback_values(message.answer.await_args.kwargs["reply_markup"])
        breakfast = menu.MenuAction.unpack(breakfast_options[0])
        assert breakfast.action == "set_mood"
        assert breakfast.menu_id != order
        async with factory() as session:
            morning = await session.get(Menu, breakfast.menu_id)
            assert morning.managed_photo_first == "cover"
            assert morning.managed_dish_entry is None
        callback.data = "menu_new:dinner"
        mood = menu.MenuAction(action="set_mood", menu_id=order, category="family")
        before = message.answer.await_count
        await menu.select_menu_mood(callback, mood, factory)
        assert message.answer.await_count == before
        assert callback.answer.await_args.kwargs["show_alert"]

        # A published rollback/restart must not reorder already open drafts.
        monkeypatch.setattr(managed_menu_steps, "current_plan", lambda: None)
        await menu.select_menu_treatment(callback, appearance, factory)
        options = callback_values(message.answer.await_args.kwargs["reply_markup"])
        assert menu.MenuAction.unpack(options[0]).action == "set_mood"
        await menu.select_menu_mood(callback, mood, factory)
        options = callback_values(message.answer.await_args.kwargs["reply_markup"])
        assert [menu.MenuAction.unpack(option).action for option in options[:2]] == ["choose_cuisine", "bulk_items"]
        await menu.choose_cuisine(callback, menu.MenuAction(action="choose_cuisine", menu_id=order), factory)
        cuisine_actions = callback_values(message.edit_text.await_args.kwargs["reply_markup"])
        await menu.apply_cuisine(callback, menu.MenuAction.unpack(cuisine_actions[0]), factory)
        assert "Блюда в подборке" not in message.edit_text.await_args.args[0]
        assert menu.MenuAction.unpack(callback_values(message.edit_text.await_args.kwargs["reply_markup"])[0]).action == "req_spread"
        await menu.prompt_menu_plan(callback, menu.MenuAction(action="bulk_items", menu_id=order), state, factory)
        state.get_data.return_value = state.update_data.await_args.kwargs
        message.text = "Омлет\nКофе"
        await menu.receive_dish_list(message, state, factory)
        options = callback_values(message.answer.await_args.kwargs["reply_markup"])
        assert menu.MenuAction.unpack(options[0]).action == "req_spread"
        await menu.prompt_photo(callback, menu.MenuAction(action="req_cover", menu_id=order), state, factory)
        assert callback.answer.await_args.kwargs["show_alert"]
        async with factory() as session:
            repo = MenuRepository(session)
            with pytest.raises(ValueError, match="First photo"):
                await repo.set_photos(order, cover="cover.jpg")
        for role, next_action in (("spread", "req_cover"), ("cover", "review_order")):
            await menu.prompt_photo(callback, menu.MenuAction(action=f"req_{role}", menu_id=order), state, factory)
            waiting = getattr(menu.PremiumMenuStates, f"waiting_for_{role}")
            state.set_state.assert_awaited_with(waiting)
            state.get_state.return_value = waiting.state
            state.get_data.return_value = {"menu_id": order}
            message.photo = [SimpleNamespace(file_id=role)]
            message.answer.return_value = SimpleNamespace(message_id=11)
            monkeypatch.setattr(menu, "StorageService", lambda settings, role=role: SimpleNamespace(
                save_telegram_photo=AsyncMock(return_value=f"{role}.jpg"),
            ))
            await menu.receive_photo(message, state, None, None, factory)
            options = callback_values(message.answer.await_args.kwargs["reply_markup"])
            assert menu.MenuAction.unpack(options[0]).action == next_action
        async with factory() as session:
            saved = await session.get(Menu, order)
            assert saved.managed_menu_step is None
            assert saved.managed_photo_first == "spread"
            assert saved.managed_dish_entry == "cuisine"
            assert saved.cover_photo_path == "cover.jpg" and saved.spread_photo_path == "spread.jpg"
            assert saved.portrait_ai_consent is None
            assert saved.visual_style == appearance.category and saved.menu_mood == "family"
            saved.is_paid = True
            await session.commit()
        await menu.select_menu_treatment(callback, appearance, factory)
        assert callback.answer.await_args.kwargs["show_alert"]
        await menu.create_meal_menu(callback, state, factory)
        new_id = state.update_data.await_args.kwargs["menu_id"]
        async with factory() as session:
            new = await session.get(Menu, new_id)
            assert new.managed_photo_first is None and new.managed_dish_entry is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_flexible_intake_can_skip_choices_and_download_a_public_file(tmp_path, monkeypatch):
    from app.services import managed_menu_steps

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'flexible-menu.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    user = SimpleNamespace(id=246)
    message = SimpleNamespace(answer=AsyncMock(), answer_document=AsyncMock(), from_user=user)
    callback = SimpleNamespace(answer=AsyncMock(), from_user=user, message=message, data="menu_new:breakfast")
    state = SimpleNamespace(set_state=AsyncMock(), update_data=AsyncMock())
    plan = managed_menu_steps.MenuPlan(
        1, ("dishes", "cover", "spread", "review"), ("appearance", "cuisine", "spread", "cover", "review"),
        intro=("file", "Скачать пример"), dinner_intro=("text", "<b>Пример текста</b>"),
    )
    monkeypatch.setattr(managed_menu_steps, "current_plan", lambda: plan)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add(Customer(
                telegram_user_id=user.id, language=Language.RU, name="Guest",
                phone="+380123456789", country="Ukraine", city="Kyiv",
            ))
            await session.commit()
        await menu.create_meal_menu(callback, state, factory)
        button = message.answer.await_args_list[0].kwargs["reply_markup"].inline_keyboard[0][0]
        assert button.text == "📎 Скачать пример"
        sample = menu.MenuAction.unpack(button.callback_data)
        assert sample.action == "managed_sample"
        assert "Напишите блюда" in message.answer.await_args.args[0]
        message.answer_document.assert_not_awaited()
        async with factory() as session:
            draft = await session.get(Menu, sample.menu_id)
            assert (draft.managed_menu_step, draft.menu_mood, draft.visual_style) == (None, "romantic", "light")
        await menu.send_managed_menu_sample(callback, sample, factory)
        assert message.answer_document.await_args.args[0].filename == "Food-Porn-menu-example.jpg"
        callback.from_user = SimpleNamespace(id=247)
        message.answer_document.reset_mock()
        await menu.send_managed_menu_sample(callback, sample, factory)
        message.answer_document.assert_not_awaited()
        callback.from_user = user
        callback.data = "menu_new:dinner"
        message.answer.reset_mock()
        await menu.create_meal_menu(callback, state, factory)
        assert message.answer.await_args_list[0].args[0] == "<b>Пример текста</b>"
        assert message.answer.await_args_list[0].kwargs["parse_mode"] is None
        assert menu.MenuAction.unpack(callback_values(message.answer.await_args.kwargs["reply_markup"])[0]).action == (
            "set_treatment"
        )
        option = menu.MenuAction.unpack(callback_values(message.answer.await_args.kwargs["reply_markup"])[0])
        monkeypatch.setattr(managed_menu_steps, "current_plan", lambda: None)
        await menu.select_menu_treatment(callback, option, factory)
        assert "Выберите кухню" in message.answer.await_args.args[0]
    finally:
        await engine.dispose()
