import pytest

from app.bot.portrait_review_ui import LABELS, appearance_keyboard, preset_keyboard
from app.services.portrait_appearance import OPTIONS, automatic_appearance, build_appearance_prompt


@pytest.mark.parametrize("meal", ["breakfast", "dinner"])
@pytest.mark.parametrize("role", ["cover", "spread"])
def test_automatic_appearance_is_complete(meal, role):
    choices = automatic_appearance(meal, "festive", role)
    assert choices.keys() == OPTIONS.keys()
    assert all(value in OPTIONS[key] for key, value in choices.items())
    prompt = build_appearance_prompt(choices)
    assert all(f"{key}: {value}" in prompt for key, value in choices.items())


@pytest.mark.parametrize("language", ["ru", "uk", "en"])
def test_grouped_appearance_keyboard(language):
    keyboard = appearance_keyboard(1, "cover", {}, language)
    callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
    assert sum(":group:" in callback for callback in callbacks) == 4
    assert any(callback.endswith(":note") for callback in callbacks)
    assert any(callback.endswith(":reset") for callback in callbacks)
    assert preset_keyboard(1, "cover", language).inline_keyboard
    assert all(value in LABELS for values in OPTIONS.values() for value in values)


def test_custom_note_reaches_prompt():
    assert "Keep my hair color" in build_appearance_prompt({}, "Keep my hair color")
    with pytest.raises(ValueError):
        build_appearance_prompt({}, "x" * 301)
