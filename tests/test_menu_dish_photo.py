from types import SimpleNamespace

import pytest
from PIL import Image

from app.database.models import ItemCategory
from app.render.booklet import BookletRenderer
from app.services.menu_editorial import editorial_plan
from app.services.menu_living_scene import plan_living_scene
from app.services.prompt_builder import PromptBuilder


@pytest.mark.parametrize("theme", ["light", "dark", "color"])
def test_artwork_keeps_whole_photo_and_enriches_color_only_in_render(tmp_path, theme):
    raw = Image.new("RGB", (140, 100))
    raw.paste((152, 76, 62), (0, 0, 70, 50))
    raw.paste((80, 140, 75), (70, 0, 140, 50))
    raw.paste((85, 97, 140), (0, 50, 70, 100))
    raw.paste((190, 165, 80), (70, 50, 140, 100))
    path = tmp_path / "plate.png"
    raw.save(path)
    original = path.read_bytes()

    renderer = BookletRenderer(tmp_path)
    renderer._apply_style(SimpleNamespace(
        id=7, visual_style=theme,
        editorial_plan=editorial_plan(7, theme, ["Шакшука"]),
    ))
    fitted = renderer._editorial_dish_image(path, 84, 200)

    assert fitted.size == (84, 60)
    assert path.read_bytes() == original
    corners = tuple(fitted.getpixel(point) for point in ((0, 0), (83, 0), (0, 59), (83, 59)))
    assert [pix.index(max(pix)) for pix in corners] == [0, 1, 2, 0]
    assert max(corners[0]) - min(corners[0]) > 90


def test_food_brief_leaves_room_for_the_entire_plate():
    scene = plan_living_scene(meal="breakfast", mood="romantic", order_seed=4, treatment="dark")
    p = PromptBuilder().build(SimpleNamespace(title="Шакшука", category=ItemCategory.MAIN), scene=scene)
    assert "the entire dish" in p and "all four sides" in p
    assert "rich natural colors" in p and "avoid muddy shadows" in p
