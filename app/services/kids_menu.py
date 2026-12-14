"""Themed menus that never require or consume personal imagery."""

from pathlib import Path
from unicodedata import category

ASSET_DIR = Path(__file__).resolve().parents[1] / "render" / "assets" / "kids"

# Keys are stored in Menu.visual_style. Keep the prefix distinct from adult themes.
THEMES = {
    "kids_space": (("Космічна станція", "Космическая станция", "Space Station"),
                   ("Назви страву для екіпажу!", "Придумай название для блюда экипажа!", "Name a dish for the crew!"),
                   ("#10244A", "#F5F9FF", "#FFCF44")),
    "kids_lab": (("Лабораторія див", "Лаборатория чудес", "Wonder Lab"),
                 ("Вигадай назву для свого лимонаду!", "Придумай название для своего лимонада!", "Invent a name for your lemonade!"),
                 ("#663456", "#FFF3FA", "#A44180")),
    "kids_dino": (("Долина динозаврів", "Долина динозавров", "Dinosaur Valley"),
                  ("Яка страва сподобалась би динозавру?", "Какое блюдо понравилось бы динозавру?", "Which dish would a dinosaur pick?"),
                  ("#244638", "#F2F8DF", "#477A38")),
    "kids_race": (("Гоночний гараж", "Гоночный гараж", "Racing Garage"),
                  ("Придумай назву для своєї команди!", "Придумай название для своей команды!", "Name your racing team!"),
                  ("#17365A", "#FFF6E6", "#BA392B")),
    "kids_ocean": (("Підводне місто", "Подводный город", "Underwater City"),
                   ("Придумай назву для підводного ресторану!", "Придумай название для подводного ресторана!", "Name an underwater restaurant!"),
                   ("#084159", "#E6FBFF", "#007D83")),
    "kids_dragon": (("Школа драконів", "Школа драконов", "Dragon School"),
                    ("Що ти приготуєш для дракона?", "Что ты приготовишь для дракона?", "What would you cook for a dragon?"),
                    ("#422A5C", "#FFF3E7", "#8B4A72")),
    "kids_mage": (("Школа магії", "Школа магии", "School of Magic"),
                  ("Вигадай заклинання для десерту!", "Придумай заклинание для десерта!", "Invent a spell for dessert!"),
                  ("#163B33", "#F5F4DC", "#407B56")),
}


def kids_theme(menu) -> str | None:
    key = getattr(menu, "visual_style", None)
    return key if key in THEMES else getattr(menu, "kids_theme", None)


def theme_art(theme: str) -> Path:
    if theme not in THEMES:
        raise ValueError("Unknown kids menu theme")
    path = ASSET_DIR / f"{theme}.jpg"
    if not path.is_file():
        raise ValueError("Kids menu theme artwork is unavailable")
    return path


def kids_text(language, values: tuple[str, str, str]) -> str:
    return values[{"uk": 0, "ru": 1, "en": 2}.get(str(language), 1)]


def clean_display_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not 1 <= len(name) <= 30 or not any(c.isalpha() for c in name) or any(
        c not in " -'’" and category(c)[0] not in {"L", "M"} for c in name
    ):
        raise ValueError("Expected a short name or nickname")
    return name


def kids_photo_fields_empty(menu) -> bool:
    return not any(getattr(menu, field, None) for field in (
        "cover_photo_path", "spread_photo_path", "cover_telegram_file_id",
        "spread_telegram_file_id", "portrait_ai_consent",
    ))
