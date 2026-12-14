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
    assert actions[:5] == [
        "prod_food_porn", "prod_manifestation", "prod_little_legend",
        "home_orders", "home_services",
    ]
    assert not any(action in actions for action in (
        "home_instruction", "home_faq", "home_support",
        "home_referral", "choose_language",
    ))


def test_main_menu_admin_entry_is_separate():
    actions = _actions(get_products_menu_keyboard(user_id=123, lang="en", is_admin=True))
    assert actions[:5] == [
        "prod_food_porn", "prod_manifestation", "prod_little_legend",
        "home_orders", "home_services",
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
        answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()),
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
        answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()),
    )
    state = SimpleNamespace(get_state=AsyncMock(return_value=WallpaperStates.waiting_for_product.state))
    await wallpaper.change_gift_product_from_review(callback, state)
    assert callback.answer.await_args.kwargs["show_alert"] is True
    callback.message.answer.assert_not_awaited()


def guide_callback(action):
    return SimpleNamespace(
        data=action, from_user=SimpleNamespace(id=42, language_code="uk"),
        message=SimpleNamespace(answer=AsyncMock(), answer_photo=AsyncMock()), answer=AsyncMock(),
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
    assert _actions(args.kwargs["reply_markup"]) == [cta, "home_instruction"]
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
