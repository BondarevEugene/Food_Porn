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
        assert f"{reserved} side" in x.prompt(role="cover")


@pytest.mark.parametrize(("w", "h"), [(120, 60), (60, 120)])
def test_editorial_photos_preserve_every_corner_without_overlay(tmp_path, w, h):
    from PIL import Image, ImageDraw, ImageOps

    from app.render.booklet import BookletRenderer

    source = Image.new("RGB", (w, h), (145, 23, 205))
    draw = ImageDraw.Draw(source)
    corners = {(0, 0): (255, 0, 0), (w - 1, 0): (0, 255, 0),
               (0, h - 1): (0, 0, 255), (w - 1, h - 1): (255, 255, 0)}
    for (x, y), color in corners.items():
        draw.rectangle((max(0, x-10), max(0, y-10), min(w-1, x+10), min(h-1, y+10)), fill=color)
    path = tmp_path / "portrait.png"
    source.save(path)

    renderer = BookletRenderer(tmp_path)
    renderer.DPI = 55
    plan = editorial_plan(1003, "light", ["Шакшука"])
    menu = SimpleNamespace(
        meal_period="breakfast", editorial_plan=plan, visual_style="light", id=1003,
        customer=SimpleNamespace(language="ru", name="Анна"),
        cover_photo_path=str(path), spread_photo_path=str(path),
    )
    renderer._apply_style(menu)
    box = (0, 0, renderer._px(210), renderer._px(297))
    for role in ("cover", "spread"):
        page = Image.new("RGB", box[2:], renderer.PANEL)
        pad = renderer._px(8)
        if role == "cover":
            renderer._draw_cover(page, box, menu)
            zone = (0, renderer._px(68), box[2], box[3] - pad)
            assert any(color == renderer.GOLD for _, color in page.crop((0, 0, box[2], zone[1])).getcolors(4096))
        else:
            renderer._draw_editorial_spread(page, box, menu, [], True)
            zone = (pad, pad, box[2] - pad, box[3] - pad)
        expected = ImageOps.contain(source, (zone[2] - zone[0], zone[3] - zone[1]), Image.Resampling.LANCZOS)
        x = zone[0] + (zone[2] - zone[0] - expected.width) // 2
        y = zone[1] + (zone[3] - zone[1] - expected.height) // 2
        assert page.crop((x, y, x + expected.width, y + expected.height)).tobytes() == expected.tobytes()
