from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from app.database.models import ItemCategory
from app.render.booklet import BookletRenderer
from app.render.kids_menu import _center
from app.services.menu_editorial import editorial_plan
from app.services.menu_wizard import display_dish_title, parse_menu_plan

REPORTED = "Паста карбонара с креветками"
LONG = "Филе палтуса под сливочно-лимонным соусом со свежими овощами, зеленью, розмарином, запечённым картофелем и ароматным сливочным маслом с чесноком и лаймом"
LONG_UK = "Салат із запеченими овочами, курячим філе та кремовим соусом з лимонним соком, свіжою зеленню і хрусткими грінками"
LONG_EN = "Roasted vegetable and shrimp pasta with fresh basil, creamy lemon sauce, crispy garlic breadcrumbs and grated parmesan cheese"


def test_reported_spelling_variant_and_full_input():
    original = "Паста карбонара с креветкам"
    assert display_dish_title(original) == REPORTED
    assert display_dish_title(REPORTED) == REPORTED
    assert display_dish_title("  Паста  карбонара с  креветкам  ") == REPORTED
    assert parse_menu_plan(REPORTED)[0].title == REPORTED
    assert parse_menu_plan(original)[0].title == original


@pytest.mark.parametrize("title", [REPORTED, LONG, LONG_UK, LONG_EN, "Ш" * 180])
def test_valid_title_keeps_every_glyph_inside_measured_caption(tmp_path, monkeypatch, title):
    renderer = BookletRenderer(tmp_path)
    page = Image.new("RGB", (800, 300), "black")
    draw = ImageDraw.Draw(page)
    original = ImageDraw.ImageDraw.multiline_text
    calls = []
    box = (15, 20, 695, 180)

    def capture(drawing, xy, text, **kwargs):
        bounds = drawing.multiline_textbbox(xy, text, font=kwargs["font"], spacing=kwargs["spacing"], align=kwargs["align"])
        assert box[0] <= bounds[0] <= bounds[2] <= box[2]
        assert box[1] <= bounds[1] <= bounds[3] <= box[3]
        calls.append(text)
        return original(drawing, xy, text, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "multiline_text", capture)
    renderer._fit_card_title(draw, title, box, compact=True, centered=True)
    assert len(calls) == 1
    assert "".join(calls[0].split()) == "".join(title.split())
    assert "…" not in calls[0]


@pytest.mark.parametrize("output_format", ["a3", "a4", "mobile"])
@pytest.mark.parametrize("theme", ["light", "dark", "color"])
def test_actual_pdf_keeps_all_dish_and_drink_names(tmp_path, monkeypatch, output_format, theme):
    # Use actual renderer and its output PDF, including dense 18-dish layout.
    monkeypatch.setattr(BookletRenderer, "DPI", 110)
    path = tmp_path / "food.jpg"
    Image.new("RGB", (420, 420), (232, 151, 80)).save(path)
    titles = [REPORTED, LONG, LONG_UK, LONG_EN] + [f"Блюдо номер {i}" for i in range(11)]
    drinks = ["Чай с лимоном и мёдом", "Кофе со сливками", "Домашний лимонад со свежей мятой и лаймом"]
    items = [
        SimpleNamespace(id=i, title=title, category=category, position=i, image_path=str(path))
        for i, (title, category) in enumerate(
            [(title, ItemCategory.MAIN) for title in titles] + [(name, ItemCategory.DRINK) for name in drinks], 1
        )
    ]
    menu = SimpleNamespace(id=89, customer=SimpleNamespace(language="ru", name="Тест"), meal_period="dinner",
                           output_format=output_format, visual_style=theme, cover_photo_path=str(path),
                           spread_photo_path=str(path), items=items,
                           editorial_plan=editorial_plan(89, theme, titles))
    recorded = []
    original = ImageDraw.ImageDraw.multiline_text

    def capture(draw, xy, text, **kwargs):
        recorded.append(" ".join(text.split()))
        return original(draw, xy, text, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "multiline_text", capture)
    result = BookletRenderer(tmp_path / "output").render(menu)
    assert result.print_pdf.read_bytes().startswith(b"%PDF")
    for title in titles + drinks:
        assert title in recorded


def test_kids_complete_caption_with_long_word_stays_inside(tmp_path, monkeypatch):
    page = Image.new("RGB", (500, 300))
    draw = ImageDraw.Draw(page)
    original = ImageDraw.ImageDraw.multiline_text
    title = "Невероятная " + "Ш" * 150
    box = (25, 30, 475, 150)
    calls = []

    def capture(drawing, xy, text, **kwargs):
        bounds = drawing.multiline_textbbox(xy, text, font=kwargs["font"], spacing=kwargs["spacing"], align=kwargs["align"])
        assert box[0] <= bounds[0] < bounds[2] <= box[2]
        assert box[1] <= bounds[1] < bounds[3] <= box[3]
        calls.append(text)
        return original(drawing, xy, text, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "multiline_text", capture)
    _center(draw, title, box, 44, "#ffffff", complete=True, bold=True)
    assert len(calls) == 2
    assert all("".join(text.split()) == "".join(title.split()) for text in calls)
