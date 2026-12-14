"""Render prices from the catalog edited by the owner in Mini CRM."""

from app.config import Settings
from app.services.payment import PaymentService
from app.services.product_catalog import BUNDLE_KEY, catalog_rows
from app.services.settings_service import product_access


async def render_prices(
    session, lang: str, *, settings: Settings, telegram_id: int, username: str | None = None,
) -> str:
    titles = {
        "uk": ("💳 Ціни", "Ціна у рахунку бота", "Зараз немає доступних продуктів.",
               "Бот покаже доступні способи оплати. USD — для довідки."),
        "ru": ("💳 Цены", "Цена в счёте бота", "Сейчас нет доступных продуктов.",
               "Бот покажет доступные способы оплаты. USD указан для справки."),
        "en": ("💳 Prices", "See your price in the bot checkout", "No products are currently available.",
               "The bot shows available payment methods. USD is for reference."),
    }
    title, unknown, empty, note = titles.get(lang, titles["uk"])
    rows = await catalog_rows(session, lang)
    allowed = await product_access(
        session, telegram_id=telegram_id, username=username, settings=settings,
        modes={row["id"]: row["visibility"] for row in rows if not row["computed"]},
    )
    payment = PaymentService(settings)
    menu_has_live_cards = payment.mono_ready or (payment.portmone_ready and not settings.portmone_test_mode)
    amounts = []
    for row in rows:
        is_bundle = row["id"] == BUNDLE_KEY
        if not (allowed["gift"] and allowed["video"] if is_bundle else allowed.get(row["id"], False)):
            continue
        prices = row["prices"]
        live_uah = not settings.wayforpay_test_mode or (row["id"] == "menu" and menu_has_live_cards)
        parts = [
            f'{prices["stars"]} ⭐' if prices["stars"] else "",
            f'{prices["uah"]} {"UAH" if lang == "en" else "грн"}' if prices["uah"] and live_uah else "",
            f'{prices["usd"]} USD' if prices["usd"] else "",
        ]
        amounts.append(f'• <b>{row["name"]}</b>: {" / ".join(filter(None, parts)) or unknown}')
    return f"<b>{title}</b>\n\n" + ("\n".join(amounts) + f"\n\n{note}" if amounts else empty)
