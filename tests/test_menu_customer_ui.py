from types import SimpleNamespace

import pytest

from app.bot.menu_customer_ui import completed_order_keyboard, completed_order_text
from app.database.models import FileKind
from app.services.menu_delivery import MenuDeliveryUnavailable, paid_menu_document


def test_completed_order_navigation():
    keyboard = completed_order_keyboard(150, "en")
    callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
    assert "menu:download_menu:150:" in callbacks
    assert "menu:download_recipes:150:" in callbacks
    assert "menu:shopping_list:150:" in callbacks
    assert "home_orders" in callbacks
    assert "Your menu is ready" in completed_order_text(150, 5, "en")


def test_one_pdf_can_be_downloaded_even_if_other_is_missing(tmp_path):
    pdf = tmp_path / "menu.pdf"
    pdf.write_bytes(b"%PDF-" + b"x" * 1024)
    menu = SimpleNamespace(
        is_paid=True,
        files=[SimpleNamespace(kind=FileKind.PRINT_PDF, path=str(pdf))],
    )
    assert paid_menu_document(menu, FileKind.PRINT_PDF) == pdf
    with pytest.raises(MenuDeliveryUnavailable):
        paid_menu_document(menu, FileKind.RECIPE_SHEET)
    menu.is_paid = False
    with pytest.raises(MenuDeliveryUnavailable):
        paid_menu_document(menu, FileKind.PRINT_PDF)
