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
                        lambda draw, text, box: (captured.append(text), price(draw, text, box)))
    headings = []
    center = renderer._center_text
    monkeypatch.setattr(renderer, "_center_text",
                        lambda draw, text, x, y, font, fill: (headings.append(text), center(draw, text, x, y, font, fill)))
    renderer._draw_inside(Image.new("RGB", (renderer.page_w, renderer.page_h), "white"), menu)
    assert sorted(captured) == sorted(playful_prices(42, list(range(1, 2 * count + 1)), "ru").values())
    assert headings.count(RULES["ru"][0]) == 1
