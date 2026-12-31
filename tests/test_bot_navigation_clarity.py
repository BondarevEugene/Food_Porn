"""Client navigation keeps product choices separate from service actions."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot.handlers import wallpaper
from app.bot.handlers.start import get_products_menu_keyboard
from app.bot.handlers.wallpaper import (
    gift_keyboard,
    gift_photo_start_keyboard,
    gift_product_keyboard,
    gift_review_keyboard,
)
from app.bot.states.wallpaper import WallpaperStates
from app.config import Settings


def _actions(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def test_main_menu_contains_three_products_and_orders_before_services():
    actions = _actions(get_products_menu_keyboard(user_id=123, lang="uk"))
    assert actions[:7] == [
        "prod_food_porn", "prod_manifestation", "prod_little_legend", "home_examples", "home_orders", "home_prices", "home_services",
    ]
    assert not any(action in actions for action in (
        "home_instruction", "home_faq", "home_support",
        "home_referral", "choose_language",
    ))


def test_main_menu_admin_entry_is_separate():
    actions = _actions(get_products_menu_keyboard(user_id=123, lang="en", is_admin=True))
    assert actions[:7] == [
        "prod_food_porn", "prod_manifestation", "prod_little_legend", "home_examples", "home_orders", "home_prices", "home_services",
    ]
    assert actions[-1] == "admin_home"


def test_gift_style_does_not_offer_to_restart_photo_upload():
    actions = _actions(gift_keyboard("ru", "light"))
    assert actions == [
        "gift_style:dark", "gift_style:light", "gift_style:color",
        "gift_back_to_product", "back_to_products",
    ]
    assert "gift_five_photos" not in actions


def test_gift_product_choices_are_distinct_from_service_buttons():
    actions = _actions(gift_product_keyboard("uk"))
    assert actions == [
        "gift_product:collage", "gift_product:video", "gift_product:both",
        "gift_back_to_photos", "back_to_products",
    ]


def test_initial_photo_screen_has_no_styles_or_service_actions():
    assert _actions(gift_photo_start_keyboard("en")) == [
        "gift_five_photos", "back_to_products",
    ]


def test_order_review_has_one_primary_decision_and_edit_path():
    assert _actions(gift_review_keyboard("ru")) == [
        "gift_review_confirm", "gift_review_edit", "gift_review_change_product", "back_to_products",
    ]


@pytest.mark.asyncio
async def test_stale_review_buttons_do_not_change_current_order():
    callback = SimpleNamespace(
        answer=AsyncMock(), from_user=SimpleNamespace(id=42),
        message=SimpleNamespace(answer=AsyncMock()),
    )
    state = SimpleNamespace(get_state=AsyncMock(return_value=WallpaperStates.waiting_for_product.state))
    await wallpaper.edit_gift_review(callback, state)
    callback.answer.assert_awaited_once()
    assert callback.answer.await_args.kwargs["show_alert"] is True
    callback.message.answer.assert_not_awaited()
    callback.answer.reset_mock()
    await wallpaper.confirm_gift_review(
        callback, state, Settings(_env_file=None, gift_unified_checkout_enabled=True),
        None,
    )
    callback.answer.assert_awaited_once()
    assert callback.answer.await_args.kwargs["show_alert"] is True
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_change_product_from_review_preserves_draft_and_invalidates_quote():
    draft = {
        "lang": "ru", "gift_product": "both", "gift_quote_id": "old-quote",
        "goals": ["Дом у моря"] * 5, "style": "light", "photos": ["photo-1"],
    }
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=42), answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()),
    )
    state = SimpleNamespace(
        get_state=AsyncMock(return_value=WallpaperStates.waiting_for_confirmation.state),
        get_data=AsyncMock(return_value=draft.copy()),
        update_data=AsyncMock(), set_state=AsyncMock(),
    )
    await wallpaper.change_gift_product_from_review(callback, state)
    state.update_data.assert_awaited_once_with(gift_quote_id=None)
    state.set_state.assert_awaited_once_with(WallpaperStates.waiting_for_product)
    markup = callback.message.answer.await_args.kwargs["reply_markup"]
    selected = [b.text for row in markup.inline_keyboard for b in row if b.callback_data == "gift_product:both"]
    assert len(selected) == 1 and selected[0].startswith("✓ ")
    assert draft["goals"] == ["Дом у моря"] * 5
    assert draft["photos"] == ["photo-1"]


@pytest.mark.asyncio
async def test_change_product_rejects_stale_review():
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=42), answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()),
    )
    state = SimpleNamespace(get_state=AsyncMock(return_value=WallpaperStates.waiting_for_product.state))
    await wallpaper.change_gift_product_from_review(callback, state)
    assert callback.answer.await_args.kwargs["show_alert"] is True
    callback.message.answer.assert_not_awaited()


def guide_callback(action):
    return SimpleNamespace(
        data=action, from_user=SimpleNamespace(id=42, language_code="uk"),
        message=SimpleNamespace(answer=AsyncMock(), answer_photo=AsyncMock(), answer_media_group=AsyncMock()),
        answer=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_help_services_has_one_guide_and_uses_selected_language():
    from app.bot.handlers import start

    callback = guide_callback("home_services")
    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "ru"}))
    await start.home_services(callback, state)
    args = callback.message.answer.await_args
    assert "Помощь и настройки</b>\nВыберите" in args.args[0]
    assert args.kwargs["parse_mode"] == "HTML"
    assert _actions(args.kwargs["reply_markup"]) == [
        "home_instruction", "home_support", "choose_language", "home_referral", "back_to_products",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["home_instruction", "home_faq"])
async def test_current_and_legacy_help_open_same_two_product_guides(action):
    from app.bot.handlers import start

    callback = guide_callback(action)
    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "en"}))
    await start.show_instruction(callback, state)
    args = callback.message.answer.await_args
    assert "How it works" in args.args[0]
    assert _actions(args.kwargs["reply_markup"]) == [
        "help_demo:menu", "help_demo:gift", "home_services",
    ]
    callback.answer.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["uk", "ru", "en"])
@pytest.mark.parametrize("product,cta", [("menu", "prod_food_porn"), ("gift", "prod_manifestation")])
async def test_product_guide_sends_bundled_preview_and_links_to_real_entrypoint(
    monkeypatch, lang, product, cta,
):
    from PIL import Image

    from app.bot.handlers import start

    callback = guide_callback("help_demo:" + product)
    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": lang}))
    monkeypatch.setattr(start, "product_available", AsyncMock(return_value=True))
    monkeypatch.setattr(start, "get_settings", lambda: SimpleNamespace(menu_kids_enabled=True))
    await start.show_product_guide(callback, state)
    args = callback.message.answer_photo.await_args
    assert len(args.kwargs["caption"].encode("utf-16-le")) // 2 <= 1024
    assert _actions(args.kwargs["reply_markup"]) == [cta, f"help_gallery:{product}", "home_instruction"]
    with Image.open(args.args[0].path) as im:
        assert im.format == "JPEG" and min(im.size) >= 500
        im.verify()
    callback.message.answer.assert_not_called()
    callback.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_guide_falls_back_to_text_and_hides_unavailable_product(tmp_path, monkeypatch):
    from app.bot import product_help
    from app.bot.handlers import start

    callback = guide_callback("help_demo:gift")
    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "ru"}))
    monkeypatch.setattr(product_help, "ASSETS", tmp_path)
    monkeypatch.setattr(start, "product_available", AsyncMock(return_value=False))
    await start.show_product_guide(callback, state)
    args = callback.message.answer.await_args
    assert "1–7 фото" in args.args[0]
    assert "Видеоистория" not in args.args[0]
    assert _actions(args.kwargs["reply_markup"]) == ["home_instruction"]
    callback.message.answer_photo.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("product", "kids_enabled", "count"), [
    ("menu", False, 8), ("menu", True, 10), ("gift", True, 3),
])
async def test_help_gallery_bundles_examples_in_one_album(monkeypatch, product, kids_enabled, count):
    from PIL import Image

    from app.bot.handlers import start

    callback = guide_callback("help_gallery:" + product)
    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "uk"}))
    monkeypatch.setattr(start, "get_settings", lambda: SimpleNamespace(menu_kids_enabled=kids_enabled))
    await start.show_product_gallery(callback, state)
    media = callback.message.answer_media_group.await_args.kwargs["media"]
    assert len(media) == count
    assert all(item.caption for item in media)
    for item in media:
        with Image.open(item.media.path) as im:
            assert im.format == "JPEG" and min(im.size) >= 500
            im.verify()
    keyboard = callback.message.answer.await_args.kwargs["reply_markup"]
    assert _actions(keyboard) == [f"help_demo:{product}"]
    callback.message.answer_photo.assert_not_called()


@pytest.mark.asyncio
async def test_home_prices_reads_catalog_and_does_not_open_an_order(monkeypatch):
    from contextlib import asynccontextmanager

    from app.bot.handlers import start

    callback = guide_callback("home_prices")
    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "ru"}))
    session = object()

    @asynccontextmanager
    async def session_factory():
        yield session

    prices = AsyncMock(return_value="<b>Цены</b>\nМеню: 200 грн")
    monkeypatch.setattr(start, "async_session_maker", session_factory)
    monkeypatch.setattr(start, "render_prices", prices)
    await start.show_prices(callback, state)
    assert prices.await_args.args == (session, "ru")
    assert prices.await_args.kwargs["telegram_id"] == 42
    message = callback.message.answer.await_args
    assert "200 грн" in message.args[0]
    assert _actions(message.kwargs["reply_markup"]) == ["back_to_products"]
    callback.message.answer_photo.assert_not_called()


async def test_start_uses_selected_language_and_shows_one_storefront(monkeypatch):
    from app.bot.handlers import start

    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "ru", "lang_selected": True}),
                            clear=AsyncMock(), update_data=AsyncMock())
    message = SimpleNamespace(text="/start", from_user=SimpleNamespace(id=42), answer=AsyncMock(), answer_photo=AsyncMock())
    mock_home = AsyncMock(return_value=get_products_menu_keyboard(lang="ru"))
    monkeypatch.setattr(start, "get_user_products_menu_keyboard", mock_home)
    await start.cmd_start(message, state)
    message.answer.assert_not_awaited()
    message.answer_photo.assert_awaited_once()
    args = message.answer_photo.await_args
    assert args.args[0].path.name == "storefront-menu.jpg"
    assert "Завтрак как в ресторане" in args.kwargs["caption"]
    assert "PDF, рецепты и список покупок" in args.kwargs["caption"]
    assert _actions(args.kwargs["reply_markup"])[:2] == ["prod_food_porn", "prod_manifestation"]
    state.update_data.assert_awaited_once_with(ui_lang="ru", lang_selected=True)


async def test_start_for_new_customer_shows_language_choices(monkeypatch):
    from contextlib import asynccontextmanager

    from app.bot.handlers import start

    @asynccontextmanager
    async def fake_session():
        yield object()

    monkeypatch.setattr(start, "async_session_maker", fake_session)
    monkeypatch.setattr(start, "CustomerRepository", lambda _: SimpleNamespace(
        by_telegram_id=AsyncMock(return_value=None),
    ))
    message = SimpleNamespace(text="/start", from_user=SimpleNamespace(id=42), answer=AsyncMock())
    state = SimpleNamespace(get_data=AsyncMock(return_value={}), clear=AsyncMock())
    await start.cmd_start(message, state)
    message.answer.assert_awaited_once()
    assert _actions(message.answer.await_args.kwargs["reply_markup"]) == ["ui_lang:uk", "ui_lang:ru", "ui_lang:en"]


async def test_storefront_examples_respect_catalog_and_do_not_start_an_order(monkeypatch):
    from app.bot.handlers import start

    keyboard = get_products_menu_keyboard(lang="ru")
    keyboard.inline_keyboard = [row for row in keyboard.inline_keyboard if row[0].callback_data != "prod_manifestation"]
    monkeypatch.setattr(start, "get_user_products_menu_keyboard", AsyncMock(return_value=keyboard))
    callback = guide_callback("home_examples")
    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "ru"}))
    await start.show_storefront_examples(callback, state)
    assert _actions(callback.message.answer.await_args.kwargs["reply_markup"]) == ["help_demo:menu", "back_to_products"]
    assert "коллаж" not in start._storefront_text("ru", keyboard)
    callback.message.answer_photo.assert_awaited_once()
    assert callback.message.answer_photo.await_args.args[0].path.name == "menu.jpg"
    callback.message.answer_media_group.assert_not_awaited()


async def test_storefront_falls_back_to_text_if_hero_is_rejected(monkeypatch):
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import SendPhoto

    from app.bot.handlers import start

    home = get_products_menu_keyboard(lang="ru")
    monkeypatch.setattr(start, "get_user_products_menu_keyboard", AsyncMock(return_value=home))
    message = SimpleNamespace(answer=AsyncMock(), answer_photo=AsyncMock(
        side_effect=TelegramBadRequest(method=SendPhoto(chat_id=1, photo="sample"), message="Photo rejected"),
    ))
    await start._send_storefront(message, SimpleNamespace(id=1), "ru")
    assert "Завтрак как в ресторане" in message.answer.await_args.args[0]
    assert _actions(message.answer.await_args.kwargs["reply_markup"])[:2] == ["prod_food_porn", "prod_manifestation"]


async def test_storefront_respects_disabled_menu_and_keeps_other_products(monkeypatch):
    from app.bot.handlers import start

    home = get_products_menu_keyboard(lang="en")
    home.inline_keyboard = [row for row in home.inline_keyboard if row[0].callback_data != "prod_food_porn"]
    monkeypatch.setattr(start, "get_user_products_menu_keyboard", AsyncMock(return_value=home))
    message = SimpleNamespace(answer=AsyncMock(), answer_photo=AsyncMock())
    await start._send_storefront(message, SimpleNamespace(id=1), "en")
    message.answer_photo.assert_not_awaited()
    assert "a collage" in message.answer.await_args.args[0]
    assert "storybook" in message.answer.await_args.kwargs["reply_markup"].inline_keyboard[1][0].text.lower()


async def test_home_and_start_do_not_clear_an_in_progress_collage():
    from app.bot.handlers import start, wallpaper

    state = SimpleNamespace(get_data=AsyncMock(return_value={"ui_lang": "ru"}),
                            clear=AsyncMock(), update_data=AsyncMock())
    message = SimpleNamespace(text="/start", from_user=SimpleNamespace(id=42), answer=AsyncMock())
    callback = guide_callback("back_to_products")
    async with wallpaper.get_user_lock(42):
        await start.cmd_start(message, state)
        await start.callback_back_to_products(callback, state)
    state.clear.assert_not_awaited()
    message.answer.assert_awaited_once()
    callback.answer.assert_awaited_once()
