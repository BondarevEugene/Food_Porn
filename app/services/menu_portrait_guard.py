"""Editorial photos are generated scenes, never the original upload as fallback."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageOps

from app.services.menu_editorial import TREATMENTS
from app.services.menu_photo_consent import menu_photo_consent_valid

ROLES = ("cover", "spread")


class MenuPortraitUnavailable(RuntimeError):
    """Studio is disabled or a valid pair of editable scenes is unavailable."""


def menu_scene_enabled(settings, menu) -> bool:
    return menu.visual_style in TREATMENTS and (
        settings.menu_portrait_studio_enabled or menu.id in settings.menu_portrait_test_order_ids
    )


def require_menu_scene(settings, menu) -> None:
    if menu.visual_style in TREATMENTS and not menu_scene_enabled(settings, menu):
        raise MenuPortraitUnavailable("Portrait Studio disabled for this editorial menu")


def require_menu_scene_consent(menu) -> None:
    if menu.visual_style in TREATMENTS and not menu_photo_consent_valid(menu):
        raise MenuPortraitUnavailable("No consent for the current editorial portrait references")


def validate_scene_file(output: Path, source: Path, *, destination: Path) -> None:
    """Reject reused uploads, missing output, corrupt files and exact pixel copies."""
    if output.resolve() != destination.resolve() or output.resolve() == source.resolve():
        raise MenuPortraitUnavailable("Portrait Studio returned an unexpected file")
    try:
        with Image.open(source) as original, Image.open(output) as result:
            before = ImageOps.exif_transpose(original).convert("RGB")
            after = ImageOps.exif_transpose(result).convert("RGB")
            if before.size == after.size and ImageChops.difference(before, after).getbbox() is None:
                raise MenuPortraitUnavailable("Portrait Studio returned the original image")
    except OSError as exc:
        raise MenuPortraitUnavailable("Portrait Studio output could not be opened") from exc


def apply_menu_scene_images(snapshot, portraits: dict[str, Path], editorial) -> None:
    if editorial and (set(portraits) != set(ROLES) or len({p.resolve() for p in portraits.values()}) != 2):
        raise MenuPortraitUnavailable("Both editorial scenes are required before PDF assembly")
    for role in ROLES:
        if role in portraits:
            setattr(snapshot, f"{role}_photo_path", str(portraits[role]))
    snapshot.editorial_plan = editorial


def portrait_waiting_text(language) -> str:
    lang = str(getattr(language, "value", language))
    return {
        "ru": "Не удалось подготовить фото для меню. Заказ сохранён. Не создавайте новый и не оплачивайте повторно.",
        "uk": "Не вдалося підготувати фото для меню. Замовлення збережено. Не створюйте нове й не сплачуйте повторно.",
        "en": "We couldn't prepare the menu photos. Your order is saved. Please don't reorder or pay again.",
    }.get(lang, "We couldn't prepare the menu photos. Your order is saved. Please don't reorder or pay again.")
