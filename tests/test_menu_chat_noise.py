"""The automatic menu job sends status and files, not duplicate details."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from app.database.models import GenerationStatus, ItemCategory, MenuStatus
from app.workers import menu_pipeline


@pytest.mark.parametrize("language", ["ru", "uk", "en"])
async def test_automatic_paid_menu_keeps_details_in_artifacts_not_chat(monkeypatch, tmp_path, language):
    dish_photo = tmp_path / "dish.jpg"
    dish_photo.touch()
    booklet = tmp_path / "menu.pdf"
    booklet.touch()
    recipe_pdf = tmp_path / "recipes.pdf"
    recipe_pdf.touch()
    dish = SimpleNamespace(
        title="Dish", category=ItemCategory.MAIN, image_path=dish_photo,
        generation_status=GenerationStatus.DONE, meal_slot="main",
    )
    menu = SimpleNamespace(
        id=42, customer_id=1, customer=SimpleNamespace(language=language, telegram_user_id=7),
        source_channel="telegram", is_paid=True, visual_style=None, meal_period="dinner",
        menu_mood="romantic", items=[dish], cover_photo_path=dish_photo, spread_photo_path=dish_photo,
    )
    repository = SimpleNamespace(get=AsyncMock(return_value=menu), save_file=AsyncMock(), set_status=AsyncMock())
    monkeypatch.setattr(menu_pipeline, "MenuRepository", Mock(return_value=repository))
    session_context = MagicMock()
    session_context.__aenter__.return_value = SimpleNamespace(commit=AsyncMock())
    monkeypatch.setattr(
        menu_pipeline, "PortraitReviewStore",
        Mock(return_value=SimpleNamespace(mode=AsyncMock(return_value="auto"))),
    )
    monkeypatch.setattr(menu_pipeline, "has_free_generation_access", AsyncMock(return_value=False))
    monkeypatch.setattr(menu_pipeline, "menu_scene_enabled", lambda *_: True)
    choices = {"wardrobe": "test-setting"}
    monkeypatch.setattr(menu_pipeline, "automatic_appearance", lambda *_: choices)
    build_prompt = Mock(return_value="portrait-prompt with test-setting")
    monkeypatch.setattr(menu_pipeline, "build_appearance_prompt", build_prompt)
    details = {"Dish": {"ingredients": ["test-ingredient"], "recipe": "Cook."}}
    monkeypatch.setattr(menu_pipeline, "split_recipe_work", lambda _: (details, []))
    shopping = ["test-ingredient"]
    monkeypatch.setattr(menu_pipeline, "aggregate_shopping_list", lambda _: shopping)
    monkeypatch.setattr(menu_pipeline, "aggregate_shopping_sections", lambda _: [])
    monkeypatch.setattr(menu_pipeline, "menu_render_snapshot", lambda _: SimpleNamespace())
    for fn in ("apply_menu_scene_images", "validate_menu_artwork", "validate_menu_files", "save_evening_plan"):
        monkeypatch.setattr(menu_pipeline, fn, Mock())
    monkeypatch.setattr(menu_pipeline, "build_evening_plan", Mock())
    monkeypatch.setattr(menu_pipeline, "WayForPayService", Mock(return_value=SimpleNamespace(ready=False)))
    artifacts = SimpleNamespace(
        inside_preview=dish_photo, outside_preview=dish_photo, print_pdf=booklet,
        as_mapping=lambda: {},
    )
    monkeypatch.setattr(
        menu_pipeline, "BookletRenderer", Mock(return_value=SimpleNamespace(render=lambda _: artifacts)),
    )
    render_recipes = Mock(return_value=recipe_pdf)
    monkeypatch.setattr(menu_pipeline, "render_recipe_sheet", render_recipes)

    worker = SimpleNamespace(
        settings=SimpleNamespace(
            admin_telegram_ids=[], free_generation_telegram_ids=[], demo_dir=tmp_path,
            uploads_dir=tmp_path, generated_dir=tmp_path, menu_personal_look_enabled=True,
            portmone_test_mode=False,
        ),
        session_factory=Mock(return_value=session_context),
        _prepare_menu_inputs=AsyncMock(return_value=None), _notify_menu_progress=AsyncMock(),
        image_service=SimpleNamespace(edit_portrait=AsyncMock(return_value=dish_photo)),
        bot=SimpleNamespace(send_message=AsyncMock(), send_document=AsyncMock(), get_chat=AsyncMock()),
    )
    await menu_pipeline.MenuPipeline._process_unlocked(
        worker, 42, lease=SimpleNamespace(token="test", assert_owned=AsyncMock()),
    )

    assert build_prompt.call_args_list == [((choices,), {}), ((choices,), {})]
    assert worker.image_service.edit_portrait.await_count == 2
    assert all("test-setting" in call.args[1] for call in worker.image_service.edit_portrait.await_args_list)
    assert render_recipes.call_args.args[2] is shopping
    repository.set_status.assert_awaited_once_with(42, MenuStatus.COMPLETED)
    assert [call.kwargs["document"].filename for call in worker.bot.send_document.await_args_list] == [
        "menu.pdf", "recipes.pdf",
    ]
    assert worker.bot.send_message.await_count == 1  # Brief ready message only.
    assert worker._notify_menu_progress.await_count > 1
