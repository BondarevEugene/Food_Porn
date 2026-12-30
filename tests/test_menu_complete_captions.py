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


def test_long_name_expands_row_and_moves_every_later_card(tmp_path):
    renderer = BookletRenderer(tmp_path)
    page = Image.new("RGB", (2200, 3000))
    draw = ImageDraw.Draw(page)
    common = dict(columns=2, card_width=850, height=2200, gap=45,
                  title_pad=48, min_title=120, payment_height=80,
                  max_photo=500, min_photo=100)
    short = renderer._plan_photo_rows(draw, ["Омлет"] * 4, **common)
    long = renderer._plan_photo_rows(draw, [LONG, "Омлет", "Бургер", "Курица"], **common)
    assert short.font_size == long.font_size == 13
    assert short.photo_height == long.photo_height == 500
    assert long.title_heights[0] > short.title_heights[0]
    assert long.title_heights[1] == short.title_heights[1]
    assert long.row_offset(1) > short.row_offset(1)
    assert long.total_height <= common["height"]


@pytest.mark.parametrize("count", [1, 2, 6, 9, 12, 18])
def test_dense_menu_keeps_rows_inside_print_panel(tmp_path, count):
    renderer = BookletRenderer(tmp_path)
    page = Image.new("RGB", (2500, 3500))
    draw = ImageDraw.Draw(page)
    titles = [LONG, LONG_UK, LONG_EN] * 6
    width, height, gap = renderer._px(194), renderer._px(222), renderer._px(4)
    plan = renderer._plan_food_grid(draw, titles[:count], width, height, gap, 2, editorial=True)
    assert plan.total_height <= height
    assert plan.photo_height >= renderer._px(10)
    assert all(plan.row_offset(row+1) >= plan.row_offset(row) + plan.row_height(row) + gap
               for row in range(len(plan.title_heights)-1))
    assert plan.font_size >= 6  # 18 exceptionally long names on one fixed A3 panel


def test_renderer_reflows_following_rows_not_just_caption_text(tmp_path, monkeypatch):
    renderer = BookletRenderer(tmp_path)
    calls = []
    monkeypatch.setattr(renderer, "_draw_item_card",
                        lambda page, box, item, menu, **kwargs: calls.append((item.id, box, kwargs)))
    monkeypatch.setattr(renderer, "_draw_love_bill", lambda *args: None)
    box = (0, 0, renderer._px(210), renderer._px(297))
    page = Image.new("RGB", box[2:])

    def draw(titles):
        calls.clear()
        items = [SimpleNamespace(id=i, title=title, category=ItemCategory.MAIN, position=i)
                 for i, title in enumerate(titles, 1)]
        menu = SimpleNamespace(id=1, customer=SimpleNamespace(language="ru"), meal_period="dinner",
                               visual_style="dark", editorial_plan=editorial_plan(1, "dark", titles), items=items)
        renderer._apply_style(menu)
        renderer._draw_food_grid(page, box, items, menu)
        return dict((item, (rect, kw)) for item, rect, kw in calls)

    short = draw(["Омлет", "Салат", "Бургер", "Курица"])
    long = draw([LONG, "Салат", "Бургер", "Курица"])
    assert long[1][1]["allocated_title_h"] > short[1][1]["allocated_title_h"]
    assert long[3][0][1] > short[3][0][1]
    assert long[3][0][0] == short[3][0][0]
    assert long[1][1]["allocated_font_size"] == short[1][1]["allocated_font_size"] == 13


def test_long_drink_row_expands_strip_without_text_over_portrait(tmp_path, monkeypatch):
    renderer = BookletRenderer(tmp_path)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (100, 100), "orange").save(photo)
    box = (0, 0, renderer._px(210), renderer._px(297))
    page = Image.new("RGB", box[2:])
    protected = []
    monkeypatch.setattr(renderer, "_paste_scene_background", lambda page, path, panel, area: protected.append(area))

    def draw(titles):
        items = [SimpleNamespace(id=i, title=title, category=ItemCategory.DRINK, position=i, image_path=str(photo))
                 for i, title in enumerate(titles, 1)]
        menu = SimpleNamespace(id=1, customer=SimpleNamespace(language="ru"), meal_period="dinner",
                               visual_style="dark", editorial_plan=editorial_plan(1, "dark", titles), items=items,
                               spread_photo_path=str(photo))
        renderer._apply_style(menu)
        renderer._draw_editorial_spread(page, box, menu, items, True)
        return protected[-1][1]

    assert draw([LONG, "Чай", "Кофе"]) > draw(["Сок", "Чай", "Кофе"])
