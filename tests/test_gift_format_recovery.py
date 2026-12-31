"""Prevent the unconfigured video tariff from trapping a saved collage draft."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_gift_flow import GOALS, FakeState, fake_message, make_photo

from app.bot.handlers import wallpaper
from app.bot.states.wallpaper import WallpaperStates
from app.config import Settings
from app.services.gift_purchases import GiftPriceUnavailable, quote_amounts


def actions(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


@pytest.mark.asyncio
@pytest.mark.parametrize("product", ["both", "video"])
async def test_unconfigured_video_returns_to_format_before_goals(tmp_path, monkeypatch, product):
    monkeypatch.setattr("app.services.settings_service.product_available", AsyncMock(return_value=True))
    save = AsyncMock()
    monkeypatch.setattr(wallpaper, "store_gift_draft", save)
    settings = Settings(_env_file=None, storage_root=tmp_path, wayforpay_video_story_price_uah=None)
    photo = settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg"
    make_photo(photo)
    state = FakeState(lang="ru", style="color", goals=GOALS, gift_product="both", gift_quote_id="stale")
    await state.set_state(WallpaperStates.waiting_for_product)
    callback = SimpleNamespace(data=f"gift_product:{product}", from_user=SimpleNamespace(id=42),
                               message=fake_message(), answer=AsyncMock())
    # No DB is necessary to check config fallback; production additionally reads DB price overrides.
    await wallpaper.select_gift_product(callback, state, settings=settings)
    assert state.state == WallpaperStates.waiting_for_product
    assert state.data["gift_product"] is None and state.data["gift_quote_id"] is None
    assert state.data["goals"] == GOALS and state.data["style"] == "color" and photo.is_file()
    assert "тариф не настроен" in callback.message.answer.await_args.args[0]
    assert "gift_product:collage" in actions(callback.message.answer.await_args.kwargs["reply_markup"])
    callback.data = "gift_product:collage"
    await wallpaper.select_gift_product(callback, state, settings=settings)
    assert state.state == WallpaperStates.waiting_for_goals
    assert state.data["gift_product"] == "collage"
    markup = callback.message.answer.await_args.kwargs["reply_markup"]
    assert "только коллаж" in callback.message.answer.await_args.args[0]
    assert actions(markup)[3] == "gift_continue_goals"
    assert markup.inline_keyboard[3][0].text.startswith("➡️ Далее")
    generate = AsyncMock()
    monkeypatch.setattr(wallpaper, "generate_wallpapers", generate)
    callback.message.model_copy = lambda **kwargs: callback.message
    await wallpaper.continue_gift_goals(callback, state, settings, None)
    generate.assert_awaited_once()


@pytest.mark.asyncio
async def test_stale_bundle_quote_has_explicit_recovery_and_preserves_goals(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path, gift_unified_checkout_enabled=True)
    make_photo(settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg")
    state = FakeState(lang="uk", style="color", gift_product="both", gift_quote_id="stale")
    await state.set_state(WallpaperStates.waiting_for_goals)
    monkeypatch.setattr("app.services.settings_service.product_available", AsyncMock(return_value=True))
    save = AsyncMock()
    monkeypatch.setattr(wallpaper, "store_gift_draft", save)
    quote = AsyncMock(side_effect=GiftPriceUnavailable("video"))
    monkeypatch.setattr(wallpaper, "create_gift_quote", quote)
    generate = AsyncMock()
    monkeypatch.setattr(wallpaper, "generate_wallpapers", generate)
    message = fake_message()
    await wallpaper._accept_gift_goals(message, state, settings, object(), state.data, GOALS)
    assert state.state == WallpaperStates.waiting_for_product
    assert state.data["goals"] == GOALS
    assert state.data["gift_quote_id"] is None
    assert save.await_args.kwargs["stage"] == "product"
    assert save.await_args.kwargs["goals"] == GOALS
    assert "gift_product:collage" in actions(message.answer.await_args.kwargs["reply_markup"])
    generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_collage_quote_does_not_blame_video(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path, gift_unified_checkout_enabled=True)
    make_photo(settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg")
    state = FakeState(lang="ru", style="color", gift_product="collage")
    await state.set_state(WallpaperStates.waiting_for_goals)
    monkeypatch.setattr(wallpaper, "store_gift_draft", AsyncMock())
    monkeypatch.setattr(wallpaper, "create_gift_quote", AsyncMock(side_effect=ValueError("bad input")))
    message = fake_message()
    await wallpaper._accept_gift_goals(message, state, settings, object(), state.data, GOALS)
    assert "видео" not in message.answer.await_args.args[0].lower()
    assert "gift_continue_goals" in actions(message.answer.await_args.kwargs["reply_markup"])


@pytest.mark.asyncio
async def test_resume_retains_active_unpersisted_draft(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    make_photo(settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg")
    state = FakeState(lang="ru", ui_lang="ru", style="color", gift_product="collage", goals=GOALS)
    await state.set_state(WallpaperStates.waiting_for_goals)
    message = fake_message()
    await wallpaper._restore_gift(message, message.from_user, state, settings, None)
    assert state.data["goals"] == GOALS and state.data["gift_product"] == "collage"
    assert "gift_continue_goals" in actions(message.answer.await_args.kwargs["reply_markup"])


def test_tariffs_are_independent():
    assert quote_amounts("collage", collage_price=Decimal("15"), video_price=None) == (
        Decimal("15"), Decimal("0"), Decimal("15"))
    assert quote_amounts("video", collage_price=None, video_price=Decimal("49")) == (
        Decimal("0"), Decimal("49"), Decimal("49"))
    with pytest.raises(GiftPriceUnavailable, match="Video price"):
        quote_amounts("both", collage_price=Decimal("15"), video_price=None)


@pytest.mark.asyncio
async def test_public_free_collage_bypasses_quote_even_when_unified_checkout_enabled(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path,
                        public_free_generation_enabled=True, gift_unified_checkout_enabled=True)
    make_photo(settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg")
    state = FakeState(lang="ru", gift_product="collage", style="color", goals=GOALS)
    await state.set_state(WallpaperStates.waiting_for_goals)
    quote, render = AsyncMock(), AsyncMock()
    monkeypatch.setattr(wallpaper, "create_gift_quote", quote)
    monkeypatch.setattr(wallpaper, "generate_wallpapers", render)
    await wallpaper._accept_gift_goals(fake_message(), state, settings, None, state.data, GOALS)
    render.assert_awaited_once()
    quote.assert_not_awaited()


@pytest.mark.asyncio
async def test_stale_next_button_cannot_start_revised_draft(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    make_photo(settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg")
    state = FakeState(lang="ru", gift_product="collage", style="color", goals=GOALS, gift_step_message_id=200)
    await state.set_state(WallpaperStates.waiting_for_goals)
    monkeypatch.setattr("app.services.settings_service.product_available", AsyncMock(return_value=True))
    render = AsyncMock()
    monkeypatch.setattr(wallpaper, "generate_wallpapers", render)
    old = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock(),
                          message=SimpleNamespace(message_id=100, model_copy=lambda **kwargs: fake_message()))
    await wallpaper.continue_gift_goals(old, state, settings, None)
    render.assert_not_awaited()
    old.answer.assert_awaited_once()
    active = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock(),
                             message=SimpleNamespace(message_id=200, model_copy=lambda **kwargs: fake_message()))
    await wallpaper.continue_gift_goals(active, state, settings, None)
    render.assert_awaited_once()


@pytest.mark.parametrize("lang", ["uk", "ru", "en"])
def test_progress_and_primary_action_are_visible_in_all_languages(lang):
    for step in range(1, 5):
        header = wallpaper.gift_step_header(lang, step)
        assert f"{step}/4" in header and header.count("▰") == step and header.count("▱") == 4 - step
    keyboard = wallpaper._saved_goals_keyboard(lang, "color", "collage")
    assert keyboard.inline_keyboard[3][0].callback_data == "gift_continue_goals"
    assert keyboard.inline_keyboard[3][0].text.startswith("➡️")
    assert wallpaper.finish_photos_keyboard(lang).inline_keyboard[0][0].text.startswith("➡️")
