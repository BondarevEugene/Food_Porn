from datetime import date

import pytest

from app.bot.portrait_review_ui import LABELS, gallery_keyboard, preset_keyboard
from app.services.portrait_appearance import (
    OPTIONS,
    PRESETS,
    automatic_appearance,
    build_appearance_prompt,
)
from app.services.portrait_review import PortraitReview
from app.services.seasonal_looks import DEFAULTS


@pytest.mark.parametrize("meal", ["breakfast", "dinner"])
@pytest.mark.parametrize("role", ["cover", "spread"])
def test_automatic_appearance_is_complete(meal, role):
    choices = automatic_appearance(meal, "festive", role)
    assert choices.keys() == OPTIONS.keys()
    assert all(value in OPTIONS[key] for key, value in choices.items())
    prompt = build_appearance_prompt(choices)
    assert all(f"{key}: {value}" in prompt for key, value in choices.items())


@pytest.mark.parametrize("language", ["ru", "uk", "en"])
def test_ready_made_appearance_keyboard(language):
    enabled = DEFAULTS["s_new_year"].model_copy(update={"enabled": True, "starts_on": None, "ends_on": None, "repeat_yearly": False})
    disabled = DEFAULTS["s_national"]
    expired = DEFAULTS["s_santa"].model_copy(update={"enabled": True, "starts_on": date(2000, 1, 1), "ends_on": date(2000, 1, 2), "repeat_yearly": False})
    keyboard = preset_keyboard(1, "cover", language, initial=True, seasonal=[enabled, disabled, expired])
    buttons = [button for row in keyboard.inline_keyboard for button in row]
    assert len(PRESETS) == 12
    assert len(buttons) == 13 and len({button.text for button in buttons}) == 13
    assert {b.callback_data.rsplit(":", 1)[-1] for b in buttons} == {*PRESETS, enabled.code}
    assert all(len(b.callback_data.encode()) <= 64 for b in buttons)
    assert all(value in LABELS for values in OPTIONS.values() for value in values)
    review = PortraitReview()
    review.record("cover", "one.jpg")
    review.record("spread", "two.jpg")
    callbacks = [b.callback_data for row in gallery_keyboard(1, "cover", review, 0, language).inline_keyboard for b in row]
    assert any(cb.endswith(":presets") for cb in callbacks)
    assert not any(cb.endswith(":settings") for cb in callbacks)


def test_custom_note_reaches_prompt():
    assert "Keep my hair color" in build_appearance_prompt({}, "Keep my hair color")
    with pytest.raises(ValueError):
        build_appearance_prompt({}, "x" * 301)
