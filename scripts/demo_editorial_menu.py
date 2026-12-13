"""Build 3 editorial breakfast orders with supplied synthetic photo fixtures.

No live database, Telegram, payment or image provider is accessed.
Invoke with: python -m scripts.demo_editorial_menu ASSETS OUTPUT
ASSETS contains {light,dark,color}/{cover,spread}.jpg and item_1.jpg through item_9.jpg.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

from app.database.models import ItemCategory
from app.render.booklet import BookletRenderer, menu_render_snapshot
from app.services.menu_editorial import TREATMENTS, editorial_plan

DISHES = (
    "Шакшука", "Тост с авокадо", "Омлет", "Сырники", "Панкейки", "Круассан",
    "Кофе", "Чай", "Лимонад",
)


def build(assets: Path, output: Path) -> None:
    for order_id, theme in zip((1003, 1014, 1012), TREATMENTS, strict=True):
        items = [
            SimpleNamespace(
                id=i, title=title, image_path=str(assets / f"item_{i}.jpg"),
                position=i, meal_slot="breakfast",
                category=ItemCategory.DRINK if i > 6 else ItemCategory.MAIN,
            )
            for i, title in enumerate(DISHES, 1)
        ]
        menu = SimpleNamespace(
            id=order_id, visual_style=theme, meal_period="breakfast", menu_mood="romantic",
            cover_photo_path=str(assets / theme / "cover.jpg"),
            spread_photo_path=str(assets / theme / "spread.jpg"),
            items=items, customer=SimpleNamespace(language="ru", name="Анна"),
        )
        snapshot = menu_render_snapshot(menu)
        snapshot.editorial_plan = editorial_plan(order_id, theme, list(DISHES[:6]))
        result = BookletRenderer(output / theme).render(snapshot)
        print(theme, snapshot.editorial_plan.title_side, result.print_pdf)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    build(options.assets, options.output)
