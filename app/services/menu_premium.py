"""Customer experience and reference-based art direction for menu orders."""

from __future__ import annotations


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
        "No text, logos, borders, collage frames or watermarks."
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
    current = {"concept": 0, "artwork": 1, "recipes": 2, "print": 3, "check": 4}[stage]
    rows = []
    for index, label in enumerate(steps):
        icon = "✓" if index < current else "◉" if index == current else "○"
        count = f" · {done}/{total}" if index == current == 1 and total else ""
        rows.append(f"{icon} {label}{count}")
    bar = "■" * current + "□" * (len(steps) - current)
    return f"✦ {title}\n\n{bar}\n" + "\n".join(rows) + f"\n\n{footer}"
