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


@pytest.mark.parametrize("theme", ["light", "dark", "color"])
def test_grade_protects_neutral_highlights_and_enriches_muted_ingredients(theme):
    from app.render.food_grade import grade_food_photo

    sample = Image.new("RGB", (140, 40), (250, 250, 250))
    sample.paste((15, 15, 15), (0, 0, 45, 40))
    sample.paste((112, 77, 46), (45, 0, 90, 40))
    result = grade_food_photo(sample, theme)
    assert result.size == sample.size
    assert result.getpixel((120, 20)) == (250, 250, 250)
    assert max(result.getpixel((20, 20))) <= 17
    red, green, blue = result.getpixel((70, 20))
    assert red > 112 and red > green > blue and red - blue > 82
    assert sample.getpixel((70, 20)) == (112, 77, 46)


def test_legacy_food_card_uses_same_grade_without_affecting_portraits(tmp_path):
    source = Image.new("RGB", (130, 100), (121, 73, 45))
    path = tmp_path / "food.png"
    source.save(path)
    renderer = BookletRenderer(tmp_path)
    renderer._apply_style(SimpleNamespace(id=7, visual_style="dark"))

    assert renderer._portrait_contain_image(path, 65, 50).getpixel((20, 20)) == (121, 73, 45)
    dish = renderer._safe_item_image(str(path), 65, 50)
    assert dish.size == (65, 50)
    assert dish.getpixel((20, 20))[0] > 128


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 6, 8, 9, 12, 15, 18])
def test_editorial_grid_preserves_space_for_large_photos_and_all_rows(tmp_path, count):
    renderer = BookletRenderer(tmp_path)
    px = renderer._px
    width_px, height_px, gap = px(194), px(197), px(4)
    columns, width, height = renderer._editorial_food_grid(count, width_px, height_px, gap, 2)
    rows = (count + columns - 1) // columns
    photo_height = height - renderer._editorial_food_title_height(height) - px(7)
    assert rows * height + (rows - 1) * gap <= height_px
    assert columns * width + (columns - 1) * gap <= width_px
    assert photo_height >= px(12)
    if count in (5, 6):
        assert columns == 3
        assert min(width, photo_height) >= px(60)


def test_menu_prompt_requests_large_food_not_background():
    scene = plan_living_scene(meal="dinner", mood="romantic", order_seed=143, treatment="color")
    prompt = PromptBuilder().build(
        SimpleNamespace(title="Стейк", category=ItemCategory.MAIN), scene=scene,
    )

    assert "about 80 percent of the frame" in prompt
    assert "full rim" in prompt
    assert "narrow safety margin" in prompt
    assert "Pull the camera back" not in prompt


@pytest.mark.parametrize("theme", ["light", "dark", "color"])
def test_vibrance_separates_herbs_and_tomatoes_from_amber_lighting(theme):
    from app.render.food_grade import grade_food_photo

    def chroma_gain(rgb):
        source = Image.new("RGB", (30, 30), rgb)
        corrected = grade_food_photo(source, theme).getpixel((15, 15))
        return max(corrected) - min(corrected) - (max(rgb) - min(rgb))

    amber_gain = chroma_gain((135, 93, 52))
    assert chroma_gain((140, 68, 65)) > amber_gain
    assert chroma_gain((120, 134, 85)) > amber_gain
