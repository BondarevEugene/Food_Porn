from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services import recipe_generator


@pytest.mark.asyncio
async def test_unavailable_recipe_does_not_create_a_billable_placeholder(monkeypatch):
    class FailedCompletions:
        async def create(self, **kwargs):
            raise RuntimeError("service unavailable")

    monkeypatch.setattr(
        recipe_generator, "AsyncOpenAI",
        lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=FailedCompletions())),
    )
    service = recipe_generator.RecipeGeneratorService(Settings(_env_file=None, openai_api_key="test"))
    with pytest.raises(RuntimeError, match="Recipe unavailable"):
        await service.generate_menu_details(["Борщ"], "ru")


def _recipe(name):
    return {"ingredients": [f"{name} — 100 г"], "recipe": "1. Подготовить. 2. Приготовить."}


@pytest.mark.asyncio
async def test_partial_batch_keeps_good_recipes_and_repairs_only_missing_titles(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        recipe_generator, "AsyncOpenAI", lambda **kwargs: SimpleNamespace(close=AsyncMock())
    )
    service = recipe_generator.RecipeGeneratorService(Settings(_env_file=None, openai_api_key="test"))
    request = AsyncMock(side_effect=[
        {"  САЛАТ  ": _recipe("Салат"), "Плов": {"ingredients": ["Рис"], "recipe": ""}},
        {"Плов": _recipe("Рис"), "Салат": _recipe("Ненужная замена")},
    ])
    fallback = AsyncMock()
    monkeypatch.setattr(service, "_request_batch", request)
    monkeypatch.setattr(service, "_fallback_recipe", fallback)
    try:
        result = await service.generate_menu_details(["Плов", "Салат"], "ru", order_id=144)
        assert list(result) == ["Плов", "Салат"]
        assert result["Салат"]["ingredients"] == ["Салат — 100 г"]
        assert request.await_args.args[0] == ["Плов"]
        assert request.await_args.kwargs == {"repair": True}
        fallback.assert_not_awaited()
    finally:
        await service.client.close()


@pytest.mark.asyncio
async def test_missing_after_single_repair_exposes_partial_without_inventing_recipe(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        recipe_generator, "AsyncOpenAI", lambda **kwargs: SimpleNamespace(close=AsyncMock())
    )
    service = recipe_generator.RecipeGeneratorService(Settings(_env_file=None, openai_api_key="test"))
    request = AsyncMock(side_effect=[{"Салат": _recipe("Салат")}, {}])
    fallback = AsyncMock(return_value=None)
    monkeypatch.setattr(service, "_request_batch", request)
    monkeypatch.setattr(service, "_fallback_recipe", fallback)
    try:
        with pytest.raises(recipe_generator.MenuRecipesUnavailable, match="Плов") as caught:
            await service.generate_menu_details(["Салат", "Плов"])
        assert list(caught.value.partial) == ["Салат"]
        assert request.await_count == 2
        fallback.assert_awaited_once_with("Плов")
    finally:
        await service.client.close()


def test_normalized_titles_never_choose_an_ambiguous_recipe():
    raw = {"ПЛОВ": _recipe("Рис"), "плов": _recipe("Гречка")}
    assert recipe_generator._valid_details(raw, ["Плов"]) == {}


def test_stable_ids_preserve_requested_names_and_normalize_steps():
    raw = {"recipes": {
        "dish_0": {"ingredients": ["Яйца — 2 шт."], "recipe": ["Взбить яйца.", "Приготовить на сковороде."]},
        "dish_1": _recipe("Какао"),
        "dish_2": {"ingredients": [], "recipe": "Invalid"},
    }}
    result = recipe_generator._valid_details(raw, ["Омлет", "Какао", "Борщ"])
    assert list(result) == ["Омлет", "Какао"]
    assert result["Омлет"]["recipe"] == "1. Взбить яйца.\n2. Приготовить на сковороде."


def test_stable_ids_never_assign_unrequested_recipe():
    raw = {"recipes": {"dish_0": _recipe("Рис"), "dish_99": _recipe("Какао")}}
    assert list(recipe_generator._valid_details(raw, ["Плов", "Какао"])) == ["Плов"]
