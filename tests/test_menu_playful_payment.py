from types import SimpleNamespace

import pytest
from PIL import Image

from app.database.models import ItemCategory
from app.render.booklet import BookletRenderer
from app.services.menu_editorial import editorial_plan
from app.services.menu_playful_payment import CAPTIONS, RULES, playful_prices


@pytest.mark.parametrize(("language", "index"), [("ru", 0), ("uk", 1), ("en", 2)])
def test_seeded_prices_are_unique_until_the_table_runs_out(language, index):
    ids = list(range(8, 8 + len(CAPTIONS)))
    prices = playful_prices(42, ids, language)
    assert prices == playful_prices(42, ids[::-1], language)
    assert prices != playful_prices(43, ids, language)
    assert set(prices.values()) == {row[index] for row in CAPTIONS}
    more = playful_prices(42, ids + [100], language)
    assert more[100] == prices[8]


@pytest.mark.parametrize("count", [3, 18])
def test_print_layout_applies_a_price_to_every_dish_and_drink(tmp_path, monkeypatch, count):
    photo = tmp_path / "photo.jpg"
    Image.new("RGB", (180, 180), "pink").save(photo)
    items = [
        SimpleNamespace(
            id=i, title="Напиток" if i > count else "Завтрак",
            category=ItemCategory.DRINK if i > count else ItemCategory.MAIN,
            meal_slot="breakfast", position=i, image_path=str(photo),
        )
        for i in range(1, 2 * count + 1)
    ]
    menu = SimpleNamespace(
        id=42, visual_style="light", meal_period="breakfast", items=items,
        editorial_plan=editorial_plan(42, "light", ["Завтрак"]),
        customer=SimpleNamespace(language="ru", name="Анна"),
        cover_photo_path=str(photo), spread_photo_path=str(photo),
    )

    class ReducedRenderer(BookletRenderer):
        DPI = 85

    renderer = ReducedRenderer(tmp_path)
    renderer._apply_style(menu)
    captured = []
    price = renderer._draw_playful_price
    monkeypatch.setattr(renderer, "_draw_playful_price",
                        lambda draw, text, box, **kwargs: (captured.append(text), price(draw, text, box, **kwargs)))
    headings = []
    center = renderer._center_text
    monkeypatch.setattr(renderer, "_center_text",
                        lambda draw, text, x, y, font, fill: (headings.append(text), center(draw, text, x, y, font, fill)))
    renderer._draw_inside(Image.new("RGB", (renderer.page_w, renderer.page_h), "white"), menu)
    assert sorted(captured) == sorted(playful_prices(42, list(range(1, 2 * count + 1)), "ru").values())
    assert headings.count(RULES["ru"][0]) == 1


@pytest.mark.parametrize("drinks_top", [True, False])
def test_one_drink_keeps_standard_card_and_entire_photo(tmp_path, monkeypatch, drinks_top):
    from PIL import ImageDraw, ImageOps

    class PhoneProofRenderer(BookletRenderer):
        DPI = 90

    portrait_path = tmp_path / "portrait.png"
    Image.new("RGB", (70, 90), "orange").save(portrait_path)
    source = Image.new("RGB", (110, 80), "black")
    pen = ImageDraw.Draw(source)
    for area, color in (
        ((0, 0, 14, 14), "red"), ((95, 0, 109, 14), "green"),
        ((0, 65, 14, 79), "blue"), ((95, 65, 109, 79), "yellow"),
    ):
        pen.rectangle(area, fill=color)
    drink_path = tmp_path / "drink.png"
    source.save(drink_path)

    renderer = PhoneProofRenderer(tmp_path)
    placement = []
    captions = []
    paste = renderer._paste_whole_photo
    price = renderer._draw_playful_price

    def capture_photo(page, path, zone):
        if path == drink_path:
            placement.append(zone)
        paste(page, path, zone)

    def capture_price(draw, text, zone):
        captions.append(zone)
        price(draw, text, zone)

    monkeypatch.setattr(renderer, "_paste_whole_photo", capture_photo)
    monkeypatch.setattr(renderer, "_draw_playful_price", capture_price)
    panel = (0, 0, renderer._px(210), renderer._px(297))
    widths = []
    for count in (1, 2, 3):
        placement.clear()
        captions.clear()
        drinks = [SimpleNamespace(id=i + 1, title="Кофе", image_path=str(drink_path)) for i in range(count)]
        menu = SimpleNamespace(id=1012, items=drinks, visual_style="dark",
                               editorial_plan=editorial_plan(1012, "dark", ["Омлет"]),
                               customer=SimpleNamespace(language="ru"), spread_photo_path=str(portrait_path))
        renderer._apply_style(menu)
        page = Image.new("RGB", panel[2:], renderer.PANEL)
        renderer._draw_editorial_spread(page, panel, menu, drinks, drinks_top)
        assert len(placement) == len(captions) == count
        for (x1, y1, x2, y2), caption in zip(placement, captions, strict=True):
            assert y2 < caption[1] < caption[3] <= panel[3]
            expected = ImageOps.contain(source, (x2 - x1, y2 - y1), Image.Resampling.LANCZOS)
            xx = x1 + (x2 - x1 - expected.width) // 2
            yy = y1 + (y2 - y1 - expected.height) // 2
            assert page.crop((xx, yy, xx + expected.width, yy + expected.height)).tobytes() == expected.tobytes()
            widths.append(x2 - x1)
    assert len(set(widths)) == 1
    assert widths[0] < panel[2] / 3
