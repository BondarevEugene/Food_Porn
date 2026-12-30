"""
==========================================================
FOOD_PORN

Module: Recipe and Shopping List Service
Layer: Service

Responsibilities:
    - Generate recipes and ingredient lists for menu items via LLM in a single batch request
    - Optimize token usage through centralized payload formatting
    - Smart local analysis fallback for offline/no-quota mode
==========================================================
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Any

import httpx
from openai import AsyncOpenAI

from app.config import Settings
from app.database.session import async_session_maker
from app.services.cost_tracker import log_openai_response
from app.services.kids_menu import kids_recipe_allowed

logger = logging.getLogger(__name__)


class MenuRecipesUnavailable(RuntimeError):
    """Preserve valid recipes when the full package is still incomplete."""

    def __init__(self, missing: list[str], partial: dict[str, Any]) -> None:
        super().__init__(f"Recipe unavailable for dish: {missing[0]}")
        self.partial = partial
        self.missing = list(missing)


def _title_key(title: str) -> str:
    return " ".join(unicodedata.normalize("NFC", title).casefold().split())


def _valid_details(raw: Any, titles: list[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    # Stable request IDs avoid translated or rewritten dish names in provider output.
    if isinstance(raw.get("recipes"), dict) and any(f"dish_{i}" in raw["recipes"] for i in range(len(titles))):
        raw = {title: raw["recipes"].get(f"dish_{i}") for i, title in enumerate(titles)}
    keys: dict[str, list[str]] = {}
    for title in raw:
        keys.setdefault(_title_key(title), []).append(title)
    requested_keys = [_title_key(title) for title in titles]
    result = {}
    for title, normalized in zip(titles, requested_keys, strict=True):
        matches = keys.get(normalized, [])
        data = raw.get(title)
        if data is None and len(matches) == 1 and requested_keys.count(normalized) == 1:
            data = raw[matches[0]]
        if not isinstance(data, dict):
            continue
        ingredients = data.get("ingredients")
        recipe = data.get("recipe")
        if isinstance(recipe, list) and recipe and all(isinstance(step, str) and step.strip() for step in recipe):
            recipe = "\n".join(f"{index}. {step.strip()}" for index, step in enumerate(recipe, 1))
        if (
            not isinstance(ingredients, list)
            or not ingredients
            or not all(isinstance(value, str) and value.strip() for value in ingredients)
            or not isinstance(recipe, str)
            or not recipe.strip()
        ):
            continue
        item = dict(data)
        item["recipe"] = recipe
        for field in ("equipment", "allergens", "substitutions", "shopping_items"):
            if not isinstance(item.get(field), list):
                item[field] = []
        for field in ("prep_minutes", "cook_minutes", "servings"):
            try:
                item[field] = max(0, int(item.get(field) or (2 if field == "servings" else 0)))
            except (ValueError, TypeError, OverflowError):
                item[field] = 2 if field == "servings" else 0
        item.setdefault("difficulty", "medium")
        result[title] = item
    return result


class RecipeGeneratorService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value())
        self.model = settings.recipe_model

    async def generate_menu_details(
        self,
        dishes: list[str],
        language: str = "uk",
        *,
        user_id: int = 0,
        order_id: str | int | None = None,
        kids: bool = False,
    ) -> dict[str, Any]:
        """Keep usable results and repair only missing recipes once."""
        titles = list(dict.fromkeys(dishes))
        if not titles:
            return {}
        result: dict[str, Any] = {}
        child_option = {"kids": True} if kids else {}

        def valid(raw, requested):
            parsed = _valid_details(raw, requested)
            return {k: v for k, v in parsed.items() if not kids or kids_recipe_allowed(v)}

        try:
            raw = await self._request_batch(titles, language, user_id, order_id, **child_option)
        except (json.JSONDecodeError, TypeError):
            raw = {}
        except Exception:
            logger.warning("Recipe provider batch failed; checking configured fallback")
            raw = None
        result.update(valid(raw, titles))
        missing = [title for title in titles if title not in result]
        if missing:
            logger.warning("Recipe batch validation incomplete: requested=%s valid=%s missing=%s", len(titles), len(result), len(missing))
        if missing and raw is not None:
            try:
                retry = await self._request_batch(missing, language, user_id, order_id, repair=True, **child_option)
                result.update(valid(retry, missing))
            except Exception:
                logger.warning("Bounded recipe repair failed; checking configured fallback")

        remaining = []
        for title in titles:
            if title in result:
                continue
            recovered = await self._fallback_recipe(title)
            if recovered is not None and (not kids or kids_recipe_allowed(recovered)):
                result[title] = recovered
            else:
                remaining.append(title)
        if remaining:
            raise MenuRecipesUnavailable(remaining, result)
        return {title: result[title] for title in titles}

    async def _request_batch(
        self, dishes: list[str], language: str, user_id: int, order_id: str | int | None,
        *, repair: bool = False, kids: bool = False,
    ) -> Any:
        prompt = (
            f"You are a professional chef and recipe developer.\n"
            f"Language code: {language}.\n"
            f"Given this mapping of stable dish IDs to names: {json.dumps({f'dish_{i}': title for i, title in enumerate(dishes)}, ensure_ascii=False)}. Each entry is a separate recipe.\n\n"
            f"For each dish, provide:\n"
            f"1. 'ingredients': display-ready strings with precise quantities for exactly 2 servings.\n"
            f"2. 'shopping_items': objects with name, amount (number), unit, aisle "
            f"(produce, meat_fish, dairy, bakery, pantry, drinks, frozen, other), and pantry (boolean).\n"
            f"3. 'recipe': numbered, concise step-by-step instructions with food-safety cues.\n"
            f"4. 'prep_minutes' and 'cook_minutes': realistic whole-number estimates for one home cook; "
            f"use 0 cook_minutes for uncooked dishes.\n"
            f"5. 'servings': 2, 'difficulty': easy|medium|advanced, 'equipment': string list, "
            f"'allergens': string list, 'substitutions': practical string list.\n\n"
            f"Return ONLY a JSON object with a recipes object keyed by the exact stable IDs (dish_0, dish_1, etc.). Never translate, combine or rename IDs. Example:\n"
            f'{{"recipes": {{\n    "dish_0": {{\n        "ingredients": ["Potato — 500 g"],\n'
            f'        "shopping_items": [{{"name":"Potato","amount":500,"unit":"g","aisle":"produce","pantry":false}}],\n'
            f'        "recipe": "1. Prepare...\\n2. Cook...", "prep_minutes": 20, "cook_minutes": 30,\n'
            f'        "servings": 2, "difficulty": "medium", "equipment": ["pan"],\n'
            f'        "allergens": [], "substitutions": []\n    }}\n}}}}'
        )

        if kids:
            prompt += ("\nThis is a family recipe for a child menu. Never include alcohol, coffee, tea, "
                       "caffeinated drinks, energy drinks or alcoholic sauces in ingredients, substitutions "
                       "or instructions. Do not mention them as optional alternatives. "
                       "Use ordinary child-menu drinks and make cooking instructions for a supervising adult.")
        if repair:
            prompt += (
                "\nRepair batch: these are the only missing dishes. Include every listed dish "
                "and copy each stable ID verbatim; do not rename or translate keys."
            )
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0.3,
        )
        try:
            async with async_session_maker() as session:
                await log_openai_response(
                    session,
                    settings=self.settings,
                    response=response,
                    user_id=user_id,
                    model_name=self.model,
                    operation="menu_recipes_repair" if repair else "menu_recipes_batch",
                    product_type="menu",
                    order_id=order_id,
                    details={"dish_count": len(dishes), "language": str(language)},
                )
        except Exception:
            logger.exception("Failed to persist recipe generation cost")
        return json.loads(response.choices[0].message.content)

    async def _fallback_recipe(self, title: str) -> dict[str, Any] | None:
        spoonacular_key = self.settings.spoonacular_api_key.get_secret_value()
        if not spoonacular_key or spoonacular_key == "replace_me":
            return None
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    "https://api.spoonacular.com/recipes/complexSearch",
                    params={
                        "query": title, "number": 1, "addRecipeInformation": "true",
                        "fillIngredients": "true", "apiKey": spoonacular_key,
                    },
                    timeout=10.0,
                )
                response.raise_for_status()
                results = response.json().get("results") or []
            if not results:
                return None
            fallback = results[0]
            instructions = re.sub(r"<[^>]+>", "", fallback.get("instructions") or "").strip()
            ingredients = [
                f"{ing['name'].capitalize()} - {round(ing.get('amount', 1), 1)} {ing.get('unit', '')}".strip()
                for ing in (fallback.get("extendedIngredients") or []) if ing.get("name")
            ]
            if not ingredients or not instructions:
                return None
            return {
                "ingredients": ingredients, "recipe": instructions,
                "prep_minutes": 20,
                "cook_minutes": max(0, min(int(fallback.get("readyInMinutes") or 50) - 20, 180)),
                "servings": fallback.get("servings") or 2, "difficulty": "medium",
                "equipment": [], "allergens": [], "substitutions": [], "shopping_items": [],
            }
        except (httpx.HTTPError, AttributeError, ValueError, TypeError, KeyError):
            logger.warning("Recipe fallback could not return usable data")
            return None
