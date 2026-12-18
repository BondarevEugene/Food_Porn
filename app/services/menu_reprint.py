"""Rebuild a print PDF only from the assets used by an existing paid menu."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.config import Settings
from app.database.models import FileKind, ItemCategory, Menu
from app.render.booklet import BookletRenderer, menu_render_snapshot
from app.services.kids_menu import kids_photo_fields_empty, kids_theme
from app.services.menu_delivery import (
    MenuDeliveryUnavailable,
    paid_menu_document,
    paid_menu_documents,
)
from app.services.menu_editorial import TREATMENTS, editorial_plan
from app.services.menu_living_scene import plan_living_scene
from app.services.menu_portrait_guard import (
    ROLES,
    apply_menu_scene_images,
    require_menu_scene_consent,
    validate_scene_file,
)


def editorial_scene_path(source: Path, brief: str, folder: Path, role: str) -> Path:
    identity = hashlib.sha256(source.read_bytes())
    identity.update(brief.encode())
    return folder / f"editorial_{identity.hexdigest()[:24]}_{role}.jpg"


def reprint_paid_menu(menu: Menu, settings: Settings, output: Path, *, archived_pdf_verified: bool = False) -> Path:
    if not menu.is_paid:
        raise MenuDeliveryUnavailable("Order is unpaid")
    if archived_pdf_verified:
        paid_menu_document(menu, FileKind.RECIPE_SHEET)
    else:
        paid_menu_documents(menu)
    if kids_theme(menu):
        if not kids_photo_fields_empty(menu):
            raise MenuDeliveryUnavailable("Kids menus do not accept personal photos")
        return BookletRenderer(output).render(menu_render_snapshot(menu)).print_pdf
    if menu.visual_style not in TREATMENTS or not menu.cover_photo_path or not menu.spread_photo_path:
        raise MenuDeliveryUnavailable("No compatible editorial artwork")
    require_menu_scene_consent(menu)
    items = sorted(menu.items, key=lambda item: (item.position, item.id))
    plan = editorial_plan(
        menu.id, menu.visual_style,
        [item.title for item in items if item.category != ItemCategory.DRINK],
    )
    scene = None
    if menu.meal_period in {"breakfast", "lunch", "dinner"}:
        mood = menu.menu_mood
        scene = plan_living_scene(
            meal=menu.meal_period,
            mood=mood if mood in {"family", "romantic", "sensual", "festive", "playful"} else "romantic",
            order_seed=getattr(menu, "design_seed", None) or menu.id,
            treatment=menu.visual_style,
        )
    folder = settings.uploads_dir / str(menu.id)
    portraits = {}
    for role in ROLES:
        source = Path(getattr(menu, f"{role}_photo_path"))
        prompt = plan.prompt(role=role, wardrobe=scene.wardrobe if scene else "")
        destination = editorial_scene_path(source, prompt, folder, role)
        validate_scene_file(destination, source, destination=destination)
        portraits[role] = destination
    snapshot = menu_render_snapshot(menu)
    apply_menu_scene_images(snapshot, portraits, plan)
    return BookletRenderer(output).render(snapshot).print_pdf
