import pytest

from app.services.portrait_appearance import PRESETS, build_appearance_prompt


@pytest.mark.parametrize("preset", PRESETS.values())
def test_preset_is_valid(preset):
    assert "Preserve identity" in build_appearance_prompt(preset)


def test_invalid_choice():
    with pytest.raises(ValueError):
        build_appearance_prompt({"makeup": "unknown"})


def test_note_limit():
    with pytest.raises(ValueError):
        build_appearance_prompt({}, "x" * 301)


def test_every_adult_portrait_prompt_preserves_build_and_color():
    from app.services.menu_editorial import editorial_plan
    from app.services.menu_premium import portrait_prompt
    from app.services.portrait_appearance import PORTRAIT_FIDELITY

    for role in ("cover", "spread"):
        for prompt in (
            build_appearance_prompt(PRESETS["classic"]),
            editorial_plan(1, "light", ["Omelet"]).prompt(role=role),
            portrait_prompt("breakfast", "romantic", cover=role == "cover"),
        ):
            assert PORTRAIT_FIDELITY in prompt
            assert "Do not slim, bulk up" in prompt
            assert "no gray veil" in prompt
