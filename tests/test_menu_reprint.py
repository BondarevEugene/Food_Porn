from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from app.bot.handlers import menu as handler
from app.database.models import FileKind, ItemCategory
from app.render.booklet import BookletRenderer
from app.services.menu_delivery import MenuDeliveryUnavailable
from app.services.menu_editorial import editorial_plan
from app.services.menu_living_scene import plan_living_scene
from app.services.menu_photo_consent import accept_menu_photo_consent, menu_photo_fingerprint
from app.services.menu_portrait_guard import MenuPortraitUnavailable
from app.services.menu_reprint import editorial_scene_path, reprint_paid_menu


@pytest.fixture
def stored_menu(tmp_path, monkeypatch):
    monkeypatch.setattr(BookletRenderer, "DPI", 85)
    uploads = tmp_path / "uploads"
    folder = uploads / "143"
    folder.mkdir(parents=True)
    old_pdf = tmp_path / "already-delivered.pdf"
    old_pdf.write_bytes(b"%PDF-1.5\n" + b"x" * 1500)
    menu = Obj(
        id=143, visual_style="color", meal_period="dinner", menu_mood="romantic", is_paid=True,
        cover_photo_path=str(folder / "original-cover.jpg"),
        spread_photo_path=str(folder / "original-spread.jpg"),
        files=[Obj(kind=kind, path=str(old_pdf)) for kind in (FileKind.PRINT_PDF, FileKind.RECIPE_SHEET)],
        items=[Obj(id=1, title="Стейк", category=ItemCategory.MAIN, meal_slot="dinner",
                   position=1, image_path=str(folder / "steak.jpg"))],
        customer=Obj(name="Test", language="ru", telegram_user_id=100),
    )
    scene = plan_living_scene(meal="dinner", mood="romantic", order_seed=143, treatment="color")
    plan = editorial_plan(143, "color", ["Стейк"])
    scenes = {}
    for role in ("cover", "spread"):
        source = Path(getattr(menu, f"{role}_photo_path"))
        Image.new("RGB", (90, 130), "white").save(source)
        destination = editorial_scene_path(
            source, plan.prompt(role=role, wardrobe=scene.wardrobe), folder, role
        )
        Image.new("RGB", (90, 130), "salmon" if role == "cover" else "tan").save(destination)
        scenes[role] = destination
    Image.new("RGB", (70, 70), "brown").save(folder / "steak.jpg")
    accept_menu_photo_consent(menu, menu_photo_fingerprint(menu)[:24])
    return menu, Obj(uploads_dir=uploads), old_pdf, scenes


def test_reprint_saved_menu_keeps_existing_documents(stored_menu, tmp_path):
    menu, settings, original, _ = stored_menu
    old_bytes = original.read_bytes()
    pdf = reprint_paid_menu(menu, settings, tmp_path / "copy")
    assert pdf.read_bytes().startswith(b"%PDF-")
    assert pdf != original
    assert original.read_bytes() == old_bytes


def test_reprint_without_scene_never_falls_back_to_original_portrait(stored_menu, tmp_path):
    menu, settings, _, scenes = stored_menu
    scenes["spread"].unlink()
    with pytest.raises(MenuPortraitUnavailable):
        reprint_paid_menu(menu, settings, tmp_path / "copy")
    assert not (tmp_path / "copy").exists()


def test_reprint_is_not_an_unpaid_download(stored_menu, tmp_path):
    menu, settings, _, _ = stored_menu
    menu.is_paid = False
    with pytest.raises(MenuDeliveryUnavailable):
        reprint_paid_menu(menu, settings, tmp_path / "copy")


@pytest.mark.asyncio
@pytest.mark.parametrize(("user_id", "expected"), [(100, 1), (101, 0)])
async def test_reprint_command_delivers_only_to_order_owner(monkeypatch, stored_menu, user_id, expected):
    menu, settings, _, _ = stored_menu
    send = AsyncMock()
    message = Obj(from_user=Obj(id=user_id), chat=Obj(id=user_id), answer=AsyncMock(),
                  bot=Obj(send_document=send))
    factory = Mock()
    factory.return_value.__aenter__ = AsyncMock(return_value=Obj())
    factory.return_value.__aexit__ = AsyncMock()
    monkeypatch.setattr(handler.MenuRepository, "get", AsyncMock(return_value=menu))

    await handler.reprint_menu_pdf(message, Obj(args="143"), settings, factory)

    assert send.await_count == expected
    if expected:
        assert send.await_args.kwargs["chat_id"] == user_id
        assert send.await_args.kwargs["document"].filename == "Меню-143-новая-вёрстка.pdf"
