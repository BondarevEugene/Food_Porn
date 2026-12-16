"""Telegram keyboard builders for Personal Look."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.services.portrait_appearance import OPTIONS, PRESETS
from app.services.portrait_review import ROLES, PortraitReview

LABELS = {
    "makeup": ("Макияж", "Макіяж", "Makeup"),
    "lipstick": ("Помада", "Помада", "Lipstick"),
    "eyes": ("Макияж глаз", "Макіяж очей", "Eye makeup"),
    "hair": ("Причёска", "Зачіска", "Hairstyle"),
    "wardrobe": ("Одежда", "Одяг", "Clothing"),
    "color": ("Цвет одежды", "Колір одягу", "Clothing color"),
    "accessories": ("Аксессуары", "Аксесуари", "Accessories"),
    "expression": ("Выражение лица", "Вираз обличчя", "Expression"),
    "pose": ("Поза", "Поза", "Pose"),
    "lighting": ("Освещение", "Освітлення", "Lighting"),
    "retouch": ("Ретушь", "Ретуш", "Retouching"),
    "original": ("Как на фото", "Як на фото", "As in photo"),
    "none": ("Без изменений / нет", "Без змін / немає", "None"),
    "natural": ("Естественный", "Природний", "Natural"),
    "nude": ("Нюд", "Нюд", "Nude"),
    "evening": ("Вечерний", "Вечірній", "Evening"),
    "glamour": ("Гламур", "Гламур", "Glamour"),
    "smoky": ("Смоки айс", "Смокі айс", "Smoky eyes"),
    "retro": ("Ретро", "Ретро", "Retro"),
    "pink": ("Розовый", "Рожевий", "Pink"),
    "red": ("Красный", "Червоний", "Red"),
    "berry": ("Ягодный", "Ягідний", "Berry"),
    "soft": ("Мягкий", "М’який", "Soft"),
    "defined": ("Выразительный", "Виразний", "Defined"),
    "loose": ("Распущенные волосы", "Розпущене волосся", "Loose hair"),
    "straight": ("Прямые волосы", "Пряме волосся", "Straight hair"),
    "waves": ("Волны", "Хвилі", "Waves"),
    "curls": ("Локоны", "Локони", "Curls"),
    "bun": ("Пучок", "Пучок", "Bun"),
    "ponytail": ("Хвост", "Хвіст", "Ponytail"),
    "theme": ("По тематике меню", "За тематикою меню", "Menu theme"),
    "casual": ("Повседневный", "Повсякденний", "Casual"),
    "classic": ("Классический", "Класичний", "Classic"),
    "romantic": ("Романтический", "Романтичний", "Romantic"),
    "business": ("Деловой", "Діловий", "Business"),
    "white": ("Белый", "Білий", "White"),
    "black": ("Чёрный", "Чорний", "Black"),
    "cream": ("Кремовый", "Кремовий", "Cream"),
    "pastel": ("Пастельный", "Пастельний", "Pastel"),
    "emerald": ("Изумрудный", "Смарагдовий", "Emerald"),
    "navy": ("Тёмно-синий", "Темно-синій", "Navy"),
    "minimal": ("Минимальный", "Мінімальний", "Minimal"),
    "elegant": ("Элегантный", "Елегантний", "Elegant"),
    "pearls": ("Жемчуг", "Перли", "Pearls"),
    "soft_smile": ("Лёгкая улыбка", "Легка усмішка", "Soft smile"),
    "smile": ("Улыбка", "Усмішка", "Smile"),
    "confident": ("Уверенное", "Впевнене", "Confident"),
    "serene": ("Спокойное", "Спокійне", "Serene"),
    "seated": ("Сидя", "Сидячи", "Seated"),
    "standing": ("Стоя", "Стоячи", "Standing"),
    "cooking": ("За приготовлением еды", "За приготуванням їжі", "Cooking"),
    "holding_cup": ("С чашкой", "З чашкою", "Holding a cup"),
    "holding_glass": ("С бокалом", "З келихом", "Holding a glass"),
    "daylight": ("Дневной свет", "Денне світло", "Daylight"),
    "golden": ("Золотистый свет", "Золотисте світло", "Golden light"),
    "candlelight": ("Свет свечей", "Світло свічок", "Candlelight"),
    "cinematic": ("Кинематографический", "Кінематографічний", "Cinematic"),
    "editorial": ("Журнальная", "Журнальна", "Editorial"),
}


def look_text(language, ru, uk, en):
    lang = str(getattr(language, "value", language)).lower()
    return uk if lang in ("uk", "ua") else en if lang == "en" else ru


def look_label(key, language):
    return look_text(language, *LABELS[key])


def gallery_keyboard(menu_id: int, role: str, review: PortraitReview, index: int, language="ru"):
    if role not in ROLES:
        raise ValueError("Unknown role")
    variants = review.variants[role]
    if not 0 <= index < len(variants):
        raise ValueError("Unknown variant")
    prefix = f"pl:{menu_id}:{role}"
    selected = review.selected.get(role) == variants[index]
    rows = [
        [
            InlineKeyboardButton(text="◀", callback_data=f"{prefix}:view:{max(0, index - 1)}"),
            InlineKeyboardButton(text=f"{index + 1}/{len(variants)}", callback_data=f"{prefix}:view:{index}"),
            InlineKeyboardButton(text="▶", callback_data=f"{prefix}:view:{min(len(variants)-1, index+1)}"),
        ],
        [InlineKeyboardButton(text=look_text(language, "Обложка", "Обкладинка", "Cover"), callback_data=f"pl:{menu_id}:cover:view:0"),
         InlineKeyboardButton(text=look_text(language, "Разворот", "Розворот", "Inside spread"), callback_data=f"pl:{menu_id}:spread:view:0")],
    ]
    if not review.approved and not review.pending_role:
        rows.append([InlineKeyboardButton(
            text=look_text(language, "✓ Выбран", "✓ Обрано", "✓ Selected") if selected else look_text(language, "Выбрать этот образ", "Обрати цей образ", "Select this look"),
            callback_data=f"{prefix}:select:{index}",
        )])
        if review.can_revise:
            rows.append([InlineKeyboardButton(
                text=look_text(language, "🎨 Настроить образ", "🎨 Налаштувати образ", "🎨 Customize look"), callback_data=f"{prefix}:settings",
            )])
            rows.append([InlineKeyboardButton(
                text=look_text(language, "Создать новый вариант", "Створити новий варіант", "Create new version"), callback_data=f"{prefix}:presets",
            )])
        rows.insert(0, [InlineKeyboardButton(
            text=look_text(language, "✓ Всё нравится — продолжить", "✓ Все подобається — продовжити", "✓ Looks good — continue"), callback_data=f"{prefix}:approve",
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def appearance_keyboard(menu_id: int, role: str, choices: dict[str, str], language="ru", group=None, *, initial=False):
    if role not in ROLES:
        raise ValueError("Unknown role")
    prefix = f"pl:{menu_id}:{role}"
    rows = [
        [InlineKeyboardButton(
            text=f"{'✓' if key in choices else '○'} {look_label(key, language)}: {look_label(choices[key], language) if key in choices else '—'}",
            callback_data=f"{prefix}:option:{index}",
        )]
        for index, key in enumerate(OPTIONS)
        if group is not None and key in GROUPS[group][1]
    ]
    if group is None:
        rows = [[InlineKeyboardButton(text=f"{'✓' if all(k in choices for k in keys) else '◐' if any(k in choices for k in keys) else '○'} {look_text(language, *label)} · {sum(k in choices for k in keys)}/{len(keys)}", callback_data=f"{prefix}:group:{i}")] for i, (label, keys) in enumerate(GROUPS)]
        rows.append([InlineKeyboardButton(text=look_text(language, "✨ Проверить мой образ", "✨ Перевірити мій образ", "✨ Review my look"), callback_data=f"{prefix}:confirm")])
        rows.append([InlineKeyboardButton(text=look_text(language, "🎭 Готовые образы", "🎭 Готові образи", "🎭 Ready-made looks"), callback_data=f"{prefix}:presets")])
        rows.append([InlineKeyboardButton(text=look_text(language, "✍️ Дополнительные пожелания", "✍️ Додаткові побажання", "✍️ Additional preferences"), callback_data=f"{prefix}:note")])
        rows.append([InlineKeyboardButton(text=look_text(language, "Сбросить настройки", "Скинути налаштування", "Reset settings"), callback_data=f"{prefix}:reset")])
    else:
        rows.append([InlineKeyboardButton(text=look_text(language, "Все настройки", "Усі налаштування", "All settings"), callback_data=f"{prefix}:settings")])
    if group is not None:
        rows.append([InlineKeyboardButton(text=look_text(language, "✓ Проверить мой образ", "✓ Перевірити мій образ", "✓ Review my look"), callback_data=f"{prefix}:confirm")])
    else:
        other = "spread" if role == "cover" else "cover"
        rows.append([InlineKeyboardButton(text=look_text(language, "↔ Другой образ", "↔ Інший образ", "↔ Other portrait"), callback_data=f"pl:{menu_id}:{other}:settings"), InlineKeyboardButton(text=look_text(language, "📋 Копировать из другого", "📋 Копіювати з іншого", "📋 Copy from other"), callback_data=f"{prefix}:copy")])
    if not initial:
        rows.append([InlineKeyboardButton(text=look_text(language, "Назад в галерею", "Назад до галереї", "Back to gallery"), callback_data=f"{prefix}:view:0")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def option_keyboard(menu_id: int, role: str, category: int, language="ru", choices=None):
    if role not in ROLES or not 0 <= category < len(OPTIONS):
        raise ValueError("Unknown appearance category")
    key = tuple(OPTIONS)[category]
    prefix = f"pl:{menu_id}:{role}"
    rows = [
        [InlineKeyboardButton(text=f"{'✓' if (choices or {}).get(key) == value else '○'} {look_label(value, language)}", callback_data=f"{prefix}:set:{category}:{index}")]
        for index, value in enumerate(OPTIONS[key])
    ]
    group = next(i for i, (_, keys) in enumerate(GROUPS) if key in keys)
    rows.append([InlineKeyboardButton(text=look_text(language, "← Назад", "← Назад", "← Back"), callback_data=f"{prefix}:group:{group}"), InlineKeyboardButton(text=look_text(language, "☰ Все параметры", "☰ Усі параметри", "☰ All settings"), callback_data=f"{prefix}:settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


GROUPS = (
    (("💄 Макияж и лицо", "💄 Макіяж та обличчя", "💄 Makeup and face"), ("makeup", "lipstick", "eyes", "retouch")),
    (("💇 Причёска", "💇 Зачіска", "💇 Hairstyle"), ("hair",)),
    (("👗 Одежда и аксессуары", "👗 Одяг та аксесуари", "👗 Clothing and accessories"), ("wardrobe", "color", "accessories")),
    (("📸 Поза и атмосфера", "📸 Поза та атмосфера", "📸 Pose and atmosphere"), ("expression", "pose", "lighting")),
)


def preset_keyboard(menu_id, role, language="ru"):
    prefix = f"pl:{menu_id}:{role}"
    rows = [[InlineKeyboardButton(text=look_label(key, language), callback_data=f"{prefix}:preset:{key}")] for key in PRESETS]
    rows.append([InlineKeyboardButton(text=look_text(language, "Назад", "Назад", "Back"), callback_data=f"{prefix}:settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def summary_keyboard(menu_id, role, remaining, language="ru", *, initial=False):
    prefix = f"pl:{menu_id}:{role}"
    rows = []
    if initial:
        rows.append([InlineKeyboardButton(text=look_text(language, "✓ Утвердить параметры", "✓ Затвердити параметри", "✓ Confirm preferences"), callback_data=f"{prefix}:initial")])
    elif remaining == -1 or remaining > 0:
        rows.append([InlineKeyboardButton(text=look_text(language, "✨ Создать образ · 1 попытка", "✨ Створити образ · 1 спроба", "✨ Create look · 1 attempt"), callback_data=f"{prefix}:generate")])
    rows.append([InlineKeyboardButton(text=look_text(language, "☰ Все параметры", "☰ Усі параметри", "☰ All settings"), callback_data=f"{prefix}:settings")])
    if not initial:
        rows.append([InlineKeyboardButton(text=look_text(language, "🖼 Галерея", "🖼 Галерея", "🖼 Gallery"), callback_data=f"{prefix}:view:0")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
