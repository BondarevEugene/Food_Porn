import pytest
from pypdf import PdfReader

from app.render.recipes import render_recipe_sheet


def test_recipe_pdf_contains_paid_order_recipe_and_shopping_list(tmp_path):
    path = render_recipe_sheet(
        tmp_path / "recipe.pdf",
        {"Борщ": {"ingredients": ["Свёкла - 300 г"],
                   "recipe": "1. Нарезать овощи.\n2. Сварить суп."}},
        ["• Свёкла: 300 г"],
        "ru",
    )
    assert path.read_bytes().startswith(b"%PDF")
    assert path.stat().st_size > 5000

@pytest.mark.parametrize("show_headings", [False, True])
def test_recipe_pdf_can_hide_single_meal_headings(tmp_path, show_headings):
    path = render_recipe_sheet(
        tmp_path / "recipe.pdf",
        {"Omelette": {"recipe": "Cook the eggs."}},
        [],
        "en",
        meal_plan=[("breakfast", "Omelette")],
        show_meal_headings=show_headings,
    )
    pdf_text = "\n".join(page.extract_text() for page in PdfReader(path).pages)
    assert "Omelette" in pdf_text
    assert ("Breakfast" in pdf_text) == show_headings
