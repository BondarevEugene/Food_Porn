from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app.bot.handlers import menu as handlers
from app.config import Settings
from app.database.models import MenuStatus
from app.services.menu_editorial import editorial_plan
from app.services.menu_portrait_guard import (
    MenuPortraitUnavailable,
    apply_menu_scene_images,
    menu_scene_enabled,
    require_menu_scene,
    validate_scene_file,
)


def test_portrait_toggle_defaults_off_and_test_is_scoped():
    settings = Settings(_env_file=None, menu_portrait_studio_enabled=False, menu_portrait_test_order_ids="139,141")
    assert settings.menu_portrait_test_order_ids == (139, 141)
    assert menu_scene_enabled(settings, SimpleNamespace(id=139, visual_style="dark"))
    with pytest.raises(MenuPortraitUnavailable):
        require_menu_scene(settings, SimpleNamespace(id=140, visual_style="dark"))
    assert not menu_scene_enabled(settings, SimpleNamespace(id=139, visual_style="premium_dark"))
    require_menu_scene(settings, SimpleNamespace(id=139, visual_style="premium_dark"))


def test_no_copy_or_incomplete_pair_may_reach_pdf(tmp_path):
    raw, cover, spread = (tmp_path / f"{name}.png" for name in ("raw", "cover", "spread"))
    Image.new("RGB", (24, 32), "red").save(raw)
    Image.new("RGB", (24, 32), "red").save(cover)
    with pytest.raises(MenuPortraitUnavailable, match="original"):
        validate_scene_file(cover, raw, destination=cover)
    with pytest.raises(MenuPortraitUnavailable, match="unexpected"):
        validate_scene_file(raw, raw, destination=cover)
    Image.new("RGB", (24, 32), "green").save(cover)
    Image.new("RGB", (24, 32), "black").save(spread)
    validate_scene_file(cover, raw, destination=cover)
    validate_scene_file(spread, raw, destination=spread)
    snap = SimpleNamespace(cover_photo_path=str(raw), spread_photo_path=str(raw))
    plan = editorial_plan(139, "dark", ["Круассан"])
    with pytest.raises(MenuPortraitUnavailable, match="Both"):
        apply_menu_scene_images(snap, {"cover": cover}, plan)
    with pytest.raises(MenuPortraitUnavailable, match="Both"):
        apply_menu_scene_images(snap, {"cover": cover, "spread": cover}, plan)
    assert snap.cover_photo_path == str(raw)
    apply_menu_scene_images(snap, {"cover": cover, "spread": spread}, plan)
    assert Path(snap.cover_photo_path) == cover and Path(snap.spread_photo_path) == spread


@pytest.mark.parametrize("status", [MenuStatus.DRAFT, MenuStatus.QUEUED])
async def test_telegram_does_not_queue_when_studio_is_off(monkeypatch, status):
    order = SimpleNamespace(
        id=139, visual_style="dark", status=status,
        customer=SimpleNamespace(telegram_user_id=42, language="ru"),
    )
    repo = SimpleNamespace(get=AsyncMock(return_value=order), set_status=AsyncMock())
    monkeypatch.setattr(handlers, "MenuRepository", lambda *_: repo)
    manager = AsyncMock()
    callback = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock())
    pipeline = SimpleNamespace(
        settings=Settings(_env_file=None, menu_portrait_studio_enabled=False, menu_portrait_test_order_ids=()),
        submit=AsyncMock(),
    )
    await handlers.confirm_generation(
        callback, handlers.MenuAction(action="generate", menu_id=139),
        AsyncMock(), lambda: manager, pipeline,
    )
    repo.set_status.assert_not_called()
    pipeline.submit.assert_not_called()
    assert "Заказ сохранён" in callback.answer.await_args.args[0]
