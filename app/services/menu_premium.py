"""Customer experience and reference-based art direction for menu orders."""

from __future__ import annotations

from app.services.portrait_appearance import PORTRAIT_FIDELITY


def portrait_prompt(meal: str, mood: str, *, cover: bool) -> str:
    lighting = (
        "airy morning daylight, ivory linen, flowers and a refined breakfast setting"
        if meal == "breakfast"
        else "warm cinematic evening light, candles, elegant restaurant atmosphere"
    )
    wardrobe = {
        "family": "comfortable tasteful clothing",
        "festive": "elegant formal attire",
        "sensual": "tasteful romantic evening attire, fully clothed",
    }.get(mood, "refined romantic clothing")
    composition = (
        "Place the person on the right, leaving quiet negative space on the left for typography."
        if cover
        else "Create a natural seated or standing scene with the person on the right."
    )
    return (
        "Create a photorealistic editorial restaurant portrait from the supplied reference. "
        "Preserve recognizable facial features, age and identity; keep the whole face visible. "
        f"Use {lighting}; {wardrobe}. {composition} "
        "Integrate the person naturally into the environment with coherent shadows and perspective. "
        "No text, logos, borders, collage frames or watermarks. " + PORTRAIT_FIDELITY
    )


def progress_text(language: str, stage: str, done: int = 0, total: int = 0) -> str:
    lang = str(getattr(language, "value", language)).lower()
    labels = {
        "ru": ("Ваше меню рождается", "Подготовка концепции", "Изображения блюд",
               "Персональные рецепты", "Печатное оформление", "Проверка комплекта",
               "Сообщим, когда всё будет готово."),
        "uk": ("Ваше меню народжується", "Підготовка концепції", "Зображення страв",
               "Персональні рецепти", "Друковане оформлення", "Перевірка комплекту",
               "Повідомимо, коли все буде готово."),
        "en": ("Your menu is taking shape", "Creative concept", "Dish illustrations",
               "Personal recipes", "Print design", "Final checks",
               "We will let you know when everything is ready."),
    }
    title, *steps, footer = labels.get(lang, labels["ru"])
    terminal = {
        "ready": ("Предпросмотр готов. Перейдите к оплате.", "Перегляд готовий. Перейдіть до оплати.", "Preview ready. Continue to payment."),
        "checkout_unavailable": ("Комплект готов. Оплата временно недоступна.", "Комплект готовий. Оплата тимчасово недоступна.", "Files ready. Checkout temporarily unavailable."),
        "completed": ("Меню создано. Комплект доставлен.", "Меню створено. Комплект доставлено.", "Your menu is complete and delivered."),
        "failed": ("Создание приостановлено. Откройте заказ для дальнейших действий.", "Створення призупинено. Відкрийте замовлення для подальших дій.", "Creation paused. Open your order for next steps."),
        "personal_look": ("Выберите или подтвердите образ, чтобы продолжить.", "Оберіть або підтвердьте образ, щоб продовжити.", "Choose or approve your look to continue."),
    }
    if stage in terminal:
        footer = terminal[stage][{"ru": 0, "uk": 1, "en": 2}.get(lang, 0)]
    if stage == "failed":
        return f"✦ {title}\n\n{footer}"
    current = {
        "concept": 0, "personal_look": 0, "artwork": 1, "recipes": 2,
        "print": 3, "check": 4, "ready": 5, "checkout_unavailable": 5, "completed": 5,
    }[stage]
    rows = []
    for index, label in enumerate(steps):
        icon = "✓" if index < current else "◉" if index == current else "○"
        count = f" · {done}/{total}" if index == current == 1 and total else ""
        rows.append(f"{icon} {label}{count}")
    bar = "■" * current + "□" * (len(steps) - current)
    return f"✦ {title}\n\n{bar}\n" + "\n".join(rows) + f"\n\n{footer}"
