"""Regression model of the 6-dish, 2-drink order seen after recipe recovery."""

from types import SimpleNamespace

import pytest
from PIL import Image

from app.database.models import ItemCategory
from app.render.booklet import BookletRenderer, menu_render_snapshot
from app.services.menu_editorial import editorial_plan
from app.services.menu_wizard import infer_item_category


@pytest.mark.parametrize("name", ["Какао", "Какао на молоке", "Гаряче какао", "Hot cocoa"])
def test_cocoa_beverage_not_mixed_into_dishes(name):
    assert infer_item_category(name) == ItemCategory.DRINK


def test_dessert_with_cocoa_is_not_a_drink():
    assert infer_item_category("Пирог с какао") == ItemCategory.DESSERT


@pytest.mark.parametrize("lang", ["ru", "uk", "en"])
def test_cached_order_print_uses_large_photos_and_all_text(tmp_path, monkeypatch, lang):
    tile = tmp_path / "food.jpg"
    Image.new("RGB", (760, 760), (182, 72, 51)).save(tile)
    portrait = tmp_path / "portrait.jpg"
    Image.new("RGB", (700, 1000), (100, 130, 80)).save(portrait)
    titles = [
        "Плов", "Омлет", "Окрошка", "Круассан со сгущённым молоком", "Салат Цезарь",
        "Салат Оливье", "Какао", "Кофе",
    ]
    items = [
        SimpleNamespace(id=i, title=title, category=ItemCategory.MAIN if i < 8 else ItemCategory.DRINK,
                        image_path=str(tile), position=i, meal_slot="breakfast")
        for i, title in enumerate(titles, 1)
    ]
    menu = SimpleNamespace(
        id=144, customer=SimpleNamespace(name="Test", language=lang), meal_period="breakfast",
        visual_style="color", items=items, cover_photo_path=str(portrait), spread_photo_path=str(portrait),
    )
    snapshot = menu_render_snapshot(menu)
    assert items[6].category == ItemCategory.MAIN
    assert snapshot.items[6].category == ItemCategory.DRINK
    snapshot.editorial_plan = editorial_plan(144, "color", titles[:-1])

    renderer = BookletRenderer(tmp_path / "result")
    actual_photos = []
    actual_titles = []
    draw_dish = renderer._editorial_dish_image
    draw_heading = renderer._draw_editorial_cover_title

    def dish(*args):
        photo = draw_dish(*args)
        actual_photos.append(photo.size)
        return photo

    def heading(draw, title, box):
        result = draw_heading(draw, title, box)
        actual_titles.append(title)
        return result

    monkeypatch.setattr(renderer, "_editorial_dish_image", dish)
    monkeypatch.setattr(renderer, "_draw_editorial_cover_title", heading)
    files = renderer.render(snapshot)
    assert files.print_pdf.is_file()
    assert len(actual_titles) == 2
    assert len(actual_photos) == 6
    assert all(min(size) >= renderer._px(60) for size in actual_photos)
