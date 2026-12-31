"""Render prices from the catalog edited by the owner in Mini CRM."""

from app.config import Settings
from app.services.managed_commerce import menu_policy
from app.services.product_catalog import BUNDLE_KEY, catalog_rows
from app.services.settings_service import product_access

_LABELS = {
    "uk": ("💳 Ціни", "грн", "Зараз немає доступних продуктів."),
    "ru": ("💳 Цены", "грн", "Сейчас нет доступных продуктов."),
    "en": ("💳 Prices", "UAH", "No products are currently available."),
}


async def render_prices(
    session, lang: str, *, settings: Settings, telegram_id: int, username: str | None = None,
) -> str:
    title, uah_label, empty = _LABELS.get(lang, _LABELS["uk"])
    rows = await catalog_rows(session, lang)
    allowed = await product_access(
        session, telegram_id=telegram_id, username=username, settings=settings,
        modes={row["id"]: row["visibility"] for row in rows if not row["computed"]},
    )
    blocks = []
    for row in rows:
        is_bundle = row["id"] == BUNDLE_KEY
        if not (allowed["gift"] and allowed["video"] if is_bundle else allowed.get(row["id"], False)):
            continue
        if settings.public_free_generation_enabled:
            if row["id"] in {"menu", "gift", "kids_menu"}:
                label = {"uk": "Безкоштовно під час запуску", "ru": "Бесплатно в период запуска",
                         "en": "Free during launch"}.get(lang, "Безкоштовно під час запуску")
            else:
                label = {"uk": "Нові платежі тимчасово вимкнені", "ru": "Новые платежи временно отключены",
                         "en": "New payments temporarily paused"}.get(lang, "Нові платежі тимчасово вимкнені")
            blocks.append(f'<b>{row["name"]}</b>\n{label}')
            continue
        prices = row["prices"]
        # Display catalog prices independently of the payment methods enabled at checkout.
        stars = prices["stars"] or "—"
        uah = prices["uah"] or "—"
        usd = prices["usd"] or "—"
        block = f'<b>{row["name"]}</b>\n{stars} ⭐ · {uah} {uah_label} · {usd} USD'
        if row["id"] == "menu" and (policy := menu_policy(settings)):
            mode = policy["mode"]
            localized = {
                "uk": ("нові рахунки", "локальна ціна", "нові рахунки недоступні"),
                "ru": ("новые счета", "локальная цена", "новые счета недоступны"),
                "en": ("new invoices", "local price", "new invoices unavailable"),
            }.get(lang, ("нові рахунки", "локальна ціна", "нові рахунки недоступні"))
            value = (f'{policy["price_uah"]} {uah_label}' if mode == "override"
                     else localized[1] if mode == "local" else localized[2])
            block += f"\nWayForPay ({localized[0]}): {value}"
        blocks.append(block)
    return f"<b>{title}</b>\n\n" + ("\n\n".join(blocks) if blocks else empty)
