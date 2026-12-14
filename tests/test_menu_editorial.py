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
            header = page.crop((0, 0, box[2], zone[1]))
            assert any(color == renderer.GOLD for _, color in header.getcolors(header.width * header.height))
        else:
            renderer._draw_editorial_spread(page, box, menu, [], True)
            scene_pad = renderer._px(2)
            zone = (0, scene_pad, box[2], box[3] - scene_pad)
        expected = ImageOps.contain(source, (zone[2] - zone[0], zone[3] - zone[1]), Image.Resampling.LANCZOS)
        x = zone[0] + (zone[2] - zone[0] - expected.width) // 2
        y = zone[1] + (zone[3] - zone[1] - expected.height) // 2
        assert page.crop((x, y, x + expected.width, y + expected.height)).tobytes() == expected.tobytes()


def test_ambient_continuation_meets_scene_without_a_hard_edge(tmp_path):
    from PIL import Image

    from app.render.booklet import BookletRenderer

    image = Image.new("RGB", (38, 34), (202, 104, 53))
    for x in range(38):
        image.putpixel((x, 0), (80 + 3*x, 90, 60))
    src = tmp_path / "scene.png"
    image.save(src)

    renderer = BookletRenderer(tmp_path)
    renderer.PANEL = (20, 18, 14)
    panel = (10, 5, 85, 90)
    viewport = (24, 30, 62, 64)
    page = Image.new("RGB", (100, 100), (255, 255, 255))
    renderer._paste_scene_background(page, src, panel, viewport)

    assert page.crop(viewport).tobytes() == image.tobytes()
    # Adjacent ambient pixels must meet the source without a colored frame.
    assert page.crop((24, 29, 62, 30)).tobytes() == image.crop((0, 0, 38, 1)).tobytes()
    assert page.crop((23, 30, 24, 64)).tobytes() == image.crop((0, 0, 1, 34)).tobytes()
    assert page.getpixel((43, 5)) == renderer.PANEL
    assert page.getpixel((43, 89)) == renderer.PANEL
    assert page.getpixel((9, 40)) == (255, 255, 255)


@pytest.mark.parametrize(("meal", "language", "subject"), [
    ("breakfast", "ru", "каждый завтрак"),
    ("dinner", "ru", "каждый ужин"),
    ("breakfast", "uk", "кожен сніданок"),
    ("dinner", "en", "every dinner"),
    ("lunch", "ru", "каждый обед"),
])
def test_dedication_follows_the_selected_meal(meal, language, subject):
    from app.render.booklet import _cover_dedication

    greeting, first, second, farewell = _cover_dedication(meal, language)
    assert subject in first
    if language == "ru":
        assert greeting == "Душа моя,"
        assert first == f"{subject} я готовлю с любовью и трепетом к тебе."
        assert second == "И это лишь самое простое моё проявление любви."
        assert farewell == "Приятного аппетита."


@pytest.mark.parametrize("theme", TREATMENTS)
def test_dedication_fits_left_panel_in_every_treatment(tmp_path, monkeypatch, theme):
    from PIL import Image, ImageDraw

    from app.render.booklet import BookletRenderer, _cover_dedication

    renderer = BookletRenderer(tmp_path)
    menu = SimpleNamespace(
        id=42, meal_period="breakfast", customer=SimpleNamespace(language="ru"),
        visual_style=theme, editorial_plan=editorial_plan(42, theme, ["Шакшука"]),
    )
    renderer._apply_style(menu)
    w, h = renderer._px(210), renderer._px(297)
    page = Image.new("RGB", (2 * w, h), renderer.PANEL)
    untouched = page.crop((w, 0, 2 * w, h)).tobytes()
    real_draw = ImageDraw.ImageDraw.multiline_text
    drawn = []

    def record(draw, xy, words, **kwargs):
        left, top, right, bottom = draw.multiline_textbbox(
            xy, words, font=kwargs["font"], spacing=kwargs["spacing"], align=kwargs["align"],
        )
        assert 0 < left < right < w and 0 < top < bottom < h
        drawn.append(" ".join(words.split()))
        real_draw(draw, xy, words, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "multiline_text", record)
    renderer._draw_back_cover(page, (0, 0, w, h), menu)
    assert tuple(drawn) == _cover_dedication("breakfast", "ru")
    assert page.crop((w, 0, 2 * w, h)).tobytes() == untouched


@pytest.mark.parametrize("theme", TREATMENTS)
def test_long_dish_title_does_not_stop_print_pdf(tmp_path, monkeypatch, theme):
    from PIL import Image, ImageDraw

    from app.database.models import ItemCategory
    from app.render.booklet import BookletRenderer

    title = "Филе палтуса под сливочно-лимонным соусом — Chardonnay."
    dishes = [title, "Салат", "Стейк", "Ризотто", "Картофель", "Десерт"]
    source = tmp_path / "asset.png"
    Image.new("RGB", (94, 83), (221, 133, 60)).save(source)
    items = [
        SimpleNamespace(id=i, title=name, category=ItemCategory.MAIN, position=i, image_path=str(source))
        for i, name in enumerate(dishes, 1)
    ]
    menu = SimpleNamespace(
        id=145, meal_period="dinner", customer=SimpleNamespace(language="ru", name="Тест"),
        visual_style=theme, editorial_plan=editorial_plan(145, theme, dishes),
        cover_photo_path=str(source), spread_photo_path=str(source), items=items,
    )
    monkeypatch.setattr(BookletRenderer, "DPI", 110)
    recorded = []
    draw_text = ImageDraw.ImageDraw.multiline_text

    def record(draw, xy, text, **kwargs):
        if "палтуса" in text:
            recorded.append(" ".join(text.split()))
        return draw_text(draw, xy, text, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "multiline_text", record)
    pdf = BookletRenderer(tmp_path / "generated").render(menu).print_pdf
    assert pdf.read_bytes().startswith(b"%PDF-")
    assert title in recorded


def test_extreme_card_title_stays_inside_caption_without_failure(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw

    from app.render.booklet import BookletRenderer

    r = BookletRenderer(tmp_path)
    r.DPI = 110
    page = Image.new("RGB", (300, 200))
    draw = ImageDraw.Draw(page)
    calls = []
    orig = draw.multiline_text

    def capture(xy, text, **kwargs):
        calls.append(text)
        x1, y1, x2, y2 = draw.multiline_textbbox(
            xy, text, font=kwargs["font"], spacing=kwargs["spacing"], align=kwargs["align"],
        )
        assert 5 <= x1 < x2 <= 110
        assert 10 <= y1 < y2 <= 35
        orig(xy, text, **kwargs)

    monkeypatch.setattr(draw, "multiline_text", capture)
    r._fit_card_title(draw, "Название " + "невероятнодлинное" * 40, (5, 10, 110, 35), compact=True)
    assert calls and calls[0].endswith("…")
