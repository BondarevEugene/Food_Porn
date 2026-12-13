"""Printed, non-monetary menu captions; never used by checkout or billing."""
from __future__ import annotations

from hashlib import sha256

# Keep the rows and seed namespace stable: identical inputs reproduce an order.
CAPTIONS = (
    ("1 нежный поцелуй", "1 ніжний поцілунок", "1 tender kiss"),
    ("2 крепких объятия", "2 міцні обійми", "2 tight hugs"),
    ("3 сладких поцелуя", "3 солодкі поцілунки", "3 sweet kisses"),
    ("5 искренних комплиментов", "5 щирих компліментів", "5 sincere compliments"),
    ("10 минут без телефонов", "10 хвилин без телефонів", "10 phone-free minutes"),
    ("Вечерний фильм вдвоём", "Вечірній фільм удвох", "A movie for two"),
    ("Завтрак в постель", "Сніданок у ліжко", "Breakfast in bed"),
    ("Один танец для двоих", "Один танець для двох", "One dance for two"),
    ("Улыбка с утра", "Усмішка зранку", "A morning smile"),
    ("Записка о любви", "Записка про кохання", "A little love note"),
    ("Любимая песня для меня", "Улюблена пісня для мене", "A favorite song for me"),
    ("Прогулка за руку", "Прогулянка за руку", "A walk hand in hand"),
    ("1 объятие на удачу", "1 обійми на щастя", "1 good-luck hug"),
    ("Массаж плеч: 10 минут", "Масаж плечей: 10 хвилин", "10-minute shoulder rub"),
    ("История о нас двоих", "Історія про нас двох", "A story about us"),
    ("1 тост за нас", "1 тост за нас", "1 toast to us"),
    ("Кофе вместе завтра", "Кава разом завтра", "Coffee together tomorrow"),
    ("Доброе слово на ушко", "Добре слово на вушко", "A kind word in my ear"),
)

RULES = {
    "ru": ("ПРАВИЛА ОПЛАТЫ", (
        "Поцелуй — нежный и от души.",
        "Объятие — крепкое и тёплое.",
        "Комплимент — искренний, своими словами.",
        "Время вдвоём — без спешки и телефонов.",
    ), "Это игра. Денег не нужно."),
    "uk": ("ПРАВИЛА ОПЛАТИ", (
        "Поцілунок — ніжний і від щирого серця.",
        "Обійми — міцні й теплі.",
        "Комплімент — щирий, своїми словами.",
        "Час удвох — без поспіху й телефонів.",
    ), "Це гра. Гроші не потрібні."),
    "en": ("PAYMENT RULES", (
        "A kiss: tender and from the heart.",
        "A hug: warm and snug.",
        "A compliment: sincere, in your own words.",
        "Time together: no rush and no phones.",
    ), "Just for fun. No money required."),
}


def playful_prices(order_id: int, item_ids: list[int], language: str) -> dict[int, str]:
    """Deal a seeded, order-specific set without repeats until the table runs out."""
    lang_index = {"ru": 0, "uk": 1, "en": 2}.get(language, 0)
    deck = sorted(
        range(len(CAPTIONS)),
        key=lambda i: sha256(f"printed-love-prices:v1:{order_id}:{i}".encode()).digest(),
    )
    return {
        item: CAPTIONS[deck[index % len(deck)]][lang_index]
        for index, item in enumerate(sorted(set(item_ids)))
    }
