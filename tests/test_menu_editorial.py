from types import SimpleNamespace

import pytest

from app.render.booklet import menu_render_snapshot
from app.services.menu_editorial import TREATMENTS, editorial_plan
from app.services.menu_living_scene import plan_living_scene


@pytest.mark.parametrize("theme", TREATMENTS)
def test_breakfast_keeps_explicit_theme(theme):
    plan = editorial_plan(100, theme, ["Шакшука", "Тост"])
    for role in ("cover", "spread"):
        prompt = plan.prompt(role=role)
        assert "Шакшука" in prompt
        assert "Never invent another person" in prompt
    assert plan.prompt(role="cover") != plan.prompt(role="spread")
    assert editorial_plan(100, theme, ["Шакшука", "Тост"]) == plan
    scene = plan_living_scene(meal="breakfast", mood="family", order_seed=100, treatment=theme)
    assert scene.visual_theme == theme
    menu = SimpleNamespace(
        id=100, meal_period="breakfast", menu_mood="family", visual_style=theme,
        cover_photo_path="cover.jpg", spread_photo_path="spread.jpg", items=[],
        customer=SimpleNamespace(name="Анна", language="ru"),
    )
    assert menu_render_snapshot(menu).visual_style == theme
    assert menu_render_snapshot(menu).design_preset == scene.art_direction


def test_orders_offer_different_angles_and_safe_title_sides():
    plans = [editorial_plan(i, "color", ["Шакшука"]) for i in range(1, 40)]
    assert {x.recipe for x in plans} == {0, 1, 2}
    assert {x.title_side for x in plans} == {"left", "right"}
    assert {x.drinks_top for x in plans} == {True, False}
    for x in plans:
        reserved = "right" if x.title_side == "left" else "left"
        assert f"{reserved} half" in x.prompt(role="cover")
