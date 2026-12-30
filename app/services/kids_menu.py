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
    "kids_heroes": (("Академія героїв", "Академия героев", "Hero Academy"),
                    ("Придумай своє геройське ім’я!", "Придумай своё имя супергероя!", "Invent your superhero name!"),
                    ("#183b47", "#fff0d5", "#d69c4a")),
    "kids_comic": (("Вартові міста", "Стражи города", "City Guardians"),
                   ("Обери своє ім’я героя!", "Выбери своё имя героя!", "Choose your hero name!"),
                   ("#202a49", "#f5ebff", "#9bd0ff")),
    "kids_night": (("Нічний патруль", "Ночной патруль", "Night Patrol"),
                  ("Яким буде твій геройський знак?", "Каким будет твой геройский знак?", "What will your hero emblem be?"),
                  ("#142032", "#fff1df", "#ed9e4f")),
    "kids_quantum": (("Квантовий інженер", "Квантовый инженер", "Quantum Engineer"),
                     ("Вигадай назву свого винаходу!", "Придумай название своего изобретения!", "Name your invention!"),
                     ("#253c3d", "#fff1dc", "#ffab65")),
    "kids_sky": (("Небесний дозор", "Небесный дозор", "Sky Watch"),
                 ("Обери позивний своєї команди!", "Выбери позывной своей команды!", "Choose your team's call sign!"),
                 ("#233f73", "#fff6df", "#f1c775")),
    "kids_deep": (("Вартові глибин", "Стражи глубин", "Guardians of the Deep"),
                  ("Придумай назву своєї експедиції!", "Придумай название своей экспедиции!", "Name your expedition!"),
                  ("#103f46", "#e9fff1", "#68e3cd")),
    "kids_time": (("Хранитель часу", "Хранитель времени", "Keeper of Time"),
                  ("Вигадай назву наступної таємниці!", "Придумай название следующей тайны!", "Name your next mystery!"),
                  ("#44253f", "#fff0cb", "#e5b65e")),
}


COMIC_WORLD_KEYS = ("kids_comic", "kids_night", "kids_quantum", "kids_sky", "kids_deep", "kids_time")


def kids_theme(menu) -> str | None:
    key = getattr(menu, "visual_style", None)
    return key if key in THEMES else getattr(menu, "kids_theme", None)


def theme_art(theme: str) -> Path:
    if theme not in THEMES:
        raise ValueError("Unknown kids menu theme")
    path = ASSET_DIR / (f"{theme}_scene.jpg" if theme in COMIC_WORLD_KEYS else f"{theme}.jpg")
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


# The child product intentionally accepts only recognizable ordinary drinks.
# This is an editorial guard, not a dietary/allergen or medical assessment.
_BLOCKED = frozenset({
    "wine", "vino", "vyno", "vin", "wino", "wein", "beer", "bier", "pivo", "pyvo",
    "vodka", "vodku", "gorilka", "horilka", "whisky", "whiskey", "viski", "rum",
    "rom", "cognac", "konyak", "konjak", "champagne", "shampanskoe", "shampanske",
    "prosecco", "prosekko", "liqueur", "liker", "brandy", "gin", "dzhin", "tequila",
    "tekila", "mojito", "mokhito", "margarita", "martini", "absinthe", "sambuca",
    "coffee", "coffe", "kofe", "kava", "cafe", "caffe", "kaffee", "espresso",
    "latte", "cappuccino", "kapuchino", "americano",
    "amerikano", "energetik", "energetychniy", "energy", "cola", "kola",
    "matcha", "macha", "tea", "chai", "chay", "guarana",
})
_BLOCKED_STEMS = ("alkogol", "alcohol", "energet", "kofein", "caffein", "kofeyn",
                  "shampansk", "liker", "vinom", "vynom", "vina", "vyna", "vine", "vyni", "vinu", "vynu", "espresso", "kapuchin")
_ALLOWED_DRINK_WORDS = frozenset({
    "water", "voda", "vodu", "juice", "sok", "sik", "lemonade", "limonad",
    "kompot", "compote", "mors", "milk", "moloko", "kakao", "cocoa", "uzvar",
    "smoothie", "smuzi", "smothie", "milkshake", "kefir", "kefyr",
})


class KidsMenuContentError(ValueError):
    """The child menu contains a drink outside the product's editorial policy."""


def kids_content_message(language) -> str:
    return kids_text(language, (
        "У дитячому меню не використовуємо алкоголь, каву, чай та енергетики. "
        "Обери воду, сік, компот, молоко, какао або лимонад. Виправ список і надішли ще раз.",
        "В детском меню не используем алкоголь, кофе, чай и энергетики. "
        "Выбери воду, сок, компот, молоко, какао или лимонад. Исправь список и отправь ещё раз.",
        "Kids menus exclude alcohol, coffee, tea and energy drinks. "
        "Choose water, juice, compote, milk, cocoa or lemonade. Edit and resend the list.",
    ))


def _excluded_words(value: str) -> bool:
    from app.services.menu_wizard import _normalize_words

    words = set(_normalize_words(value).split())
    return bool(words & _BLOCKED or any(w.startswith(_BLOCKED_STEMS) for w in words))


def kids_recipe_allowed(details: dict) -> bool:
    """Reject explicitly excluded ingredients and instructions, including cached recipes."""
    text_fields = [details.get("recipe", "")]
    for field in ("ingredients", "substitutions", "shopping_items"):
        for value in details.get(field) or []:
            text_fields.append(value.get("name", "") if isinstance(value, dict) else value)
    return not any(_excluded_words(str(value)) for value in text_fields)


def validate_kids_item(title: str, item_category) -> None:
    from app.services.menu_wizard import _normalize_words, infer_item_category

    if title == "—":
        return
    words = set(_normalize_words(title).split())
    if _excluded_words(title):
        raise KidsMenuContentError("Drink not permitted in kids menu")
    if str(item_category) == "drink" or str(infer_item_category(title)) == "drink":
        if not words & _ALLOWED_DRINK_WORDS:
            raise KidsMenuContentError("Choose an ordinary child-menu drink")


def validate_kids_items(items) -> None:
    for item in items:
        validate_kids_item(item.title, item.category)


def kids_input_example(language) -> str:
    return kids_text(language, (
        "🖋 <b>Збери своє меню пригод!</b>\n"
        "Напиши страви й напої з нового рядка. Заголовки — за бажанням.\n\n"
        "<pre>Сніданок\nОмлет\nКакао\n\nОбід\nБорщ\nКартопляне пюре\n\nВечеря\nКурячі котлети\nЯблучний сік</pre>\n"
        "Можна додати улюблені страви. Без алкоголю, кави, чаю та енергетиків.",
        "🖋 <b>Собери своё меню приключений!</b>\n"
        "Напиши блюда и напитки с новой строки. Заголовки — по желанию.\n\n"
        "<pre>Завтрак\nОмлет\nКакао\n\nОбед\nБорщ\nКартофельное пюре\n\nУжин\nКуриные котлеты\nЯблочный сок</pre>\n"
        "Можно добавить любимые блюда. Без алкоголя, кофе, чая и энергетиков.",
        "🖋 <b>Build your adventure menu!</b>\n"
        "List dishes and drinks, one per line. Meal headings are optional.\n\n"
        "<pre>Breakfast\nOmelet\nCocoa\n\nLunch\nSoup\nMashed potatoes\n\nDinner\nChicken patties\nApple juice</pre>\n"
        "Add your favorite dishes. No alcohol, coffee, tea or energy drinks.",
    ))
