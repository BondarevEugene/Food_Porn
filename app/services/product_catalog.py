"""Shared product catalog: one definition for Mini CRM and Telegram prices."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from app.database.models import AppSetting

CURRENCIES = ("stars", "uah", "usd")


@dataclass(frozen=True)
class Product:
    key: str
    names: tuple[str, str, str]
    keys: tuple[str, str, str]

    def price_key(self, currency: str) -> str:
        return self.keys[CURRENCIES.index(currency)]

    def label(self, language: str) -> str:
        return self.names[{"uk": 0, "ru": 1, "en": 2}.get(language, 0)]


PRODUCTS = (
    Product(
        "menu", ("Меню", "Меню", "Menu"),
        ("menu_price_stars", "menu_price_uah", "catalog_menu_price_usd"),
    ),
    Product(
        "gift", ("Колаж", "Коллаж", "Collage"),
        ("gift_price_stars", "wayforpay_wallpaper_price_uah", "catalog_gift_price_usd"),
    ),
    Product(
        "video", ("Відеоісторія", "Видеоистория", "Video story"),
        ("video_story_price_stars", "wayforpay_video_story_price_uah", "catalog_video_price_usd"),
    ),
    Product(
        "little_legend", ("Дитяча книга (PDF)", "Детская книга (PDF)", "Children’s book (PDF)"),
        ("catalog_little_legend_price_stars", "little_legend_digital_price_uah", "catalog_little_legend_price_usd"),
    ),
)
BY_KEY = {product.key: product for product in PRODUCTS}
CATALOG_PRICE_KEYS = {key for product in PRODUCTS for key in product.keys}
BUNDLE_KEY = "gift_and_video"
BUNDLE_NAMES = ("Колаж + відео", "Коллаж + видео", "Collage + video")


def price_value(raw: str | None, currency: str) -> str | None:
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    if not value.is_finite() or not 0 < value <= 100000:
        return None
    if currency == "stars":
        return str(int(value)) if value == value.to_integral_value() else None
    if value.as_tuple().exponent < -2:
        return None
    return f"{value:.2f}"


def bundle_prices(gift: dict, video: dict) -> dict[str, str | None]:
    result = {}
    for currency in CURRENCIES:
        left, right = gift[currency], video[currency]
        if left is None or right is None:
            result[currency] = None
            continue
        total = Decimal(left) + Decimal(right)
        result[currency] = str(int(total)) if currency == "stars" else f"{total:.2f}"
    return result


async def catalog_rows(session, lang: str = "ru") -> list[dict]:
    keys = CATALOG_PRICE_KEYS | {f"product_availability_{product.key}" for product in PRODUCTS}
    values = dict((await session.execute(
        select(AppSetting.key, AppSetting.value).where(AppSetting.key.in_(keys)),
    )).all())
    rows = [
        {
            "id": product.key,
            "name": product.label(lang),
            "visibility": values.get(f"product_availability_{product.key}", "public"),
            "prices": {
                currency: price_value(values.get(product.price_key(currency)), currency)
                for currency in CURRENCIES
            },
            "computed": False,
        }
        for product in PRODUCTS
    ]
    gift, video = [row for row in rows if row["id"] in ("gift", "video")]
    visibility = max(
        (gift["visibility"], video["visibility"]),
        key=lambda mode: {"public": 0, "test": 1, "off": 2}.get(mode, 2),
    )
    rows.insert(3, {
        "id": BUNDLE_KEY,
        "name": BUNDLE_NAMES[{"uk": 0, "ru": 1, "en": 2}.get(lang, 0)],
        "visibility": visibility,
        "prices": bundle_prices(gift["prices"], video["prices"]),
        "computed": True,
    })
    return rows
