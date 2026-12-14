"""Customer-facing price list backed by the same persisted tariffs as checkout."""

from app.config import Settings
from app.little_legend.commercial_catalog import crm_book_catalog_for_session
from app.services.gift_purchases import COLLAGE_PRICE_KEY, VIDEO_PRICE_KEY, db_price
from app.services.payment import PaymentService
from app.services.settings_service import product_mode_allows, product_modes
from app.services.wayforpay import WayForPayService


async def render_prices(session, lang: str, *, settings: Settings, telegram_id: int) -> str:
    copy = {
        "uk": ("💳 Ціни", "Меню", "Колаж", "Відеоісторія", "Колаж + відео", "Ціна у рахунку бота", "Зараз немає доступних продуктів."),
        "ru": ("💳 Цены", "Меню", "Коллаж", "Видеоистория", "Коллаж + видео", "Цена в счёте бота", "Сейчас нет доступных продуктов."),
        "en": ("💳 Prices", "Menu", "Collage", "Video story", "Collage + video", "See your price in the bot checkout", "No products are currently available."),
    }
    title, menu_label, collage_label, video_label, both_label, unknown, empty = copy.get(lang, copy["uk"])
    currency = "UAH" if lang == "en" else "грн"

    def amount(value):
        return f"{value:.2f} {currency}" if value is not None else unknown

    rows = []
    modes = await product_modes(session)
    owner = telegram_id in settings.admin_telegram_ids
    menu_enabled, gift_enabled, video_enabled = (
        product_mode_allows(modes[key], owner) for key in ("menu", "gift", "video")
    )
    wfp = WayForPayService(settings).ready and not settings.wayforpay_test_mode
    payment = PaymentService(settings)
    if menu_enabled:
        menu_uah = await db_price(session, "menu_price_uah")
        if not (wfp or payment.mono_ready or (payment.portmone_ready and not settings.portmone_test_mode)):
            menu_uah = None
        menu_stars = await db_price(session, "menu_price_stars")
        stars = (
            f"{int(menu_stars)} ⭐"
            if menu_stars is not None and menu_stars == menu_stars.to_integral_value() else None
        )
        prices = [amount(menu_uah)] if menu_uah is not None else []
        if stars:
            prices.append(stars)
        rows.append(f"• {menu_label}: {' / '.join(prices) or unknown}")
    if gift_enabled:
        collage = await db_price(session, COLLAGE_PRICE_KEY) if wfp and settings.gift_unified_checkout_enabled else None
        gift_stars = await db_price(session, "gift_price_stars")
        legacy = (
            not settings.gift_unified_checkout_enabled and gift_stars is not None
            and gift_stars == settings.gift_price_stars
        )
        rows.append(f"• {collage_label}: {f'{int(gift_stars)} ⭐' if legacy else amount(collage)}")
        if video_enabled:
            video = await db_price(session, VIDEO_PRICE_KEY) if wfp and settings.gift_unified_checkout_enabled else None
            rows.append(f"• {video_label}: {amount(video)}")
            rows.append(f"• {both_label}: {amount(collage + video if collage is not None and video is not None else None)}")
    if modes["little_legend"] == "public":
        try:
            catalog = await crm_book_catalog_for_session(session)
            digital = catalog.offers[0]
        except ValueError:
            digital = None
        if digital is not None and digital.available and digital.price_minor is not None:
            book_label = {
                "uk": "Дитяча книга (PDF)", "ru": "Детская книга (PDF)", "en": "Children’s book (PDF)",
            }.get(lang, "Дитяча книга (PDF)")
            rows.append(f"• {book_label}: {amount(digital.price_minor / 100)}")
    return f"<b>{title}</b>\n\n" + ("\n".join(rows) or empty)
