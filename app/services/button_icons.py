"""Consistent semantic pictograms for Telegram controls.

Icons are presentation only: never change callback data, reply-keyboard
routing values, customer text, prices or stored settings.
"""
from unicodedata import category

PRODUCT_ICONS = {
    "menu": "🍽", "kids_menu": "🚀", "gift": "🎁",
    "video": "🎬", "little_legend": "📚",
}
HOME_ICONS = {
    "prod_food_porn": PRODUCT_ICONS["menu"],
    "prod_manifestation": PRODUCT_ICONS["gift"],
    "prod_little_legend": PRODUCT_ICONS["little_legend"],
    "home_examples": "🖼",
}
KIDS_WORLD_ICONS = {
    "kids_space": "🚀", "kids_lab": "🧪", "kids_dino": "🦕",
    "kids_race": "🏁", "kids_ocean": "🐙", "kids_dragon": "🐉", "kids_mage": "🦉", "kids_heroes": "🦸", "kids_comic": "🏙️", "kids_night": "🌃", "kids_quantum": "⚙️", "kids_sky": "🛩️",
    "kids_deep": "🌊", "kids_time": "⏳",
}
FORMAT_ICONS = {"a3": "🖨️", "a4": "📄", "mobile": "📱"}
DISH_ICONS = {
    "main": "🍽️", "salad": "🥗", "drink": "🧃",
    "soup": "🥣", "appetizer": "🥪", "dessert": "🧁",
}


def with_icon(text: str, icon: str) -> str:
    """Idempotently supply a fallback without duplicating an existing symbol."""
    label = text.strip()
    if label and category(label[0]).startswith("S"):
        return label
    return f"{icon} {label}" if label else icon
