"""
==========================================================
FOOD_PORN & OLD MONEY MANIFESTATIONS
Module: Start & Onboarding Handlers (Dual Product Ecosystem with Back Navigation)
==========================================================
"""

import asyncio
import logging
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.filters.command import CommandException, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    WebAppInfo,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot import product_help
from app.bot.campaign_cards import CARDS
from app.bot.handlers.menu import begin_menu_setup
from app.bot.handlers.wallpaper import (
    get_user_lock,
    language_for,
    start_wallpaper_from_start,
    text_for,
)
from app.bot.public_prices import render_prices
from app.bot.states.wallpaper import WallpaperStates
from app.config import get_settings
from app.crm.ad_drafts import campaign_product, record_create_click, record_start
from app.crm.menu_archive_read import ArchivedPDF, find_pdf
from app.database import async_session_maker
from app.database.models import FileKind, Language, Menu, MenuStatus, ShareLink, WallpaperOrder
from app.database.repositories import CustomerRepository
from app.services import managed_presentation, managed_storefront
from app.services.admin_access import has_admin_access
from app.services.button_icons import PRODUCT_ICONS, with_icon
from app.services.menu_delivery import telegram_document
from app.services.settings_service import product_access, product_available, product_modes

router = Router(name="start")


class StorefrontCommand(Command):
    """Validate mentions when Telegram's getMe omits the optional aliases."""

    async def validate_mention(self, bot: Bot, command: CommandObject) -> None:
        if not command.mention:
            return
        identity = await bot.me()
        names = (identity.username, *(getattr(identity, "active_usernames", None) or ()))
        if not any(name and name.casefold() == command.mention.casefold() for name in names):
            raise CommandException("Command mention did not match")



@router.message(F.text.startswith("/start share_"))
async def open_shared_gift(message: Message) -> None:
    token = (message.text or "").removeprefix("/start share_").strip()
    if len(token) != 32 or not all(c.isalnum() or c in "-_" for c in token):
        await message.answer("Посилання на подарунок недійсне.")
        return
    async with async_session_maker() as session:
        link = await session.get(ShareLink, token)
        if link is None:
            await message.answer("Посилання на подарунок недійсне.")
            return
        path = None
        attachments: list[Path | ArchivedPDF] = []
        if link.kind == "menu":
            menu = await session.get(Menu, int(link.reference_id))
            if menu and menu.is_paid and menu.status not in (MenuStatus.FAILED, MenuStatus.QUEUED):
                await session.refresh(menu, ["files", "customer"])
                if menu.customer.telegram_user_id != link.owner_telegram_id:
                    await message.answer("Посилання на подарунок недійсне.")
                    return
                path = next(
                    (
                        Path(file.path)
                        for file in menu.files
                        if file.kind == FileKind.PREVIEW_OUTSIDE
                    ),
                    None,
                )
                for file in menu.files:
                    if file.kind not in (FileKind.PRINT_PDF, FileKind.RECIPE_SHEET):
                        continue
                    local = Path(file.path)
                    if local.is_file():
                        attachments.append(local)
                    elif file.kind == FileKind.PRINT_PDF:
                        archive = await find_pdf(session, menu, get_settings().storage_root)
                        if archive:
                            attachments.append(archive)
        elif link.kind == "gift":
            from app.miniapp.api import _read_job

            try:
                job = _read_job(link.owner_telegram_id, link.reference_id)
                if job["status"] == "ready":
                    if job.get("order_id"):
                        order = await session.get(WallpaperOrder, job["order_id"])
                        if order and order.paid:
                            mobile = Path(order.mobile_path)
                            path = mobile.with_name(f"preview_{mobile.stem}.jpg")
                            attachments = [mobile, Path(order.desktop_path)]
                    elif job.get("free"):
                        mobile = (
                            get_settings().generated_dir
                            / "wallpapers"
                            / str(link.owner_telegram_id)
                            / link.reference_id
                            / f"manifestation_{link.owner_telegram_id}_mobile.png"
                        )
                        path = mobile.with_name(f"preview_{mobile.stem}.jpg")
                        attachments = [
                            mobile,
                            mobile.with_name(mobile.name.replace("_mobile.png", "_desktop.png")),
                        ]
            except Exception:
                path = None
        elif link.kind == "wallpaper":
            order = await session.get(WallpaperOrder, int(link.reference_id))
            if order and order.paid and order.telegram_user_id == link.owner_telegram_id:
                mobile = Path(order.mobile_path)
                path = mobile.with_name(f"preview_{mobile.stem}.jpg")
                attachments = [mobile, Path(order.desktop_path)]
    if not path or not path.is_file():
        await message.answer("Подарунок поки недоступний.")
        return
    url = get_settings().miniapp_url
    if url:
        await message.answer(
            "Для вас підготували дещо особливе ✦ Відкрийте конверт — усередині подарунок.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="✦ Відкрити подарунок",
                            web_app=WebAppInfo(url=f"{url.rstrip('/')}/open/{token}"),
                        )
                    ]
                ]
            ),
        )
        return
    keyboard = (
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Створити власний подарунок ✦", web_app=WebAppInfo(url=url)
                    )
                ]
            ]
        )
        if url
        else None
    )
    await message.answer_photo(
        FSInputFile(str(path)),
        caption="Для вас підготували особливий подарунок 💛",
        reply_markup=keyboard,
    )
    for attachment in attachments:
        if isinstance(attachment, ArchivedPDF) or attachment.is_file():
            try:
                await message.answer_document(await telegram_document(attachment))
            except Exception:
                # Keep the share link valid; Telegram may reject an unusually large file.
                logging.getLogger(__name__).exception("Could not send shared gift file")


@router.message(F.chat.type == "private", F.text.regexp(r"^/start(?:@[A-Za-z0-9_]+)? adv_[A-Za-z0-9_-]{16}$"))
async def open_ad_link(message: Message, state: FSMContext) -> None:
    user = message.from_user
    if user is None:
        return
    # Analytics must not block landing, including for old or archived links.
    code = (message.text or "").split(" adv_", 1)[1]
    product = None
    try:
        async with asyncio.timeout(2), async_session_maker() as session:
            product = await campaign_product(session, code)
            await record_start(session, code, user.id, get_settings())
    except Exception:
        logging.getLogger(__name__).warning("Could not record an advertising start")

    # This entry point is read-only with respect to the conversation: unlike
    # plain /start, it must not abandon a pending order or contact request.
    lang = await _saved_start_language(user, await state.get_data())
    if lang is None:
        await _show_language_choice(message, campaign_code=code if product in CARDS else None)
        return
    await _send_campaign_card(message, user, lang, product, code)


@router.message(F.text.startswith("/start ref_"))
async def open_referral(message: Message, state: FSMContext) -> None:
    """Keep referral starts usable without letting them bypass onboarding."""
    inviter = (message.text or "").removeprefix("/start ref_").strip()
    if inviter.isdigit() and message.from_user and inviter != str(message.from_user.id):
        await state.update_data(referrer_telegram_id=int(inviter))
    await message.answer(
        "Вітаємо 💛 / Добро пожаловать 💛 / Welcome 💛\n\nМова / Язык / Language:",
        reply_markup=language_menu(),
    )


def get_phone_keyboard(lang: str = "uk") -> ReplyKeyboardMarkup:
    text = text_for(lang, "📱 Поділитися номером", "📱 Поделиться номером", "📱 Share phone number")
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=text, request_contact=True)],
            [
                KeyboardButton(
                    text=text_for(lang, "🏠 Головне меню", "🏠 Главное меню", "🏠 Main menu")
                )
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def get_products_menu_keyboard(
    user_id: int | None = None, lang: str = "uk", *, is_admin: bool = False
) -> InlineKeyboardMarkup:
    """Головне меню вибору продуктів екосистеми."""
    # Keep product choices distinct from examples and account actions.
    buttons = [
        [InlineKeyboardButton(
            text=text_for(lang, "🍽 Меню-подарунок", "🍽 Меню-подарок", "🍽 Gift menu"),
            callback_data="prod_food_porn",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🎁 Колаж і відеоісторія", "🎁 Коллаж и видеоистория", "🎁 Collage & video story"),
            callback_data="prod_manifestation",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "📚 Книга про дитину", "📚 Книга о ребёнке", "📚 Personal storybook"),
            callback_data="prod_little_legend",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🖼 Подивитися приклади", "🖼 Посмотреть примеры", "🖼 See examples"),
            callback_data="home_examples",
        )],
        [
            InlineKeyboardButton(
                text=text_for(lang, "📦 Мої замовлення", "📦 Мои заказы", "📦 My orders"),
                callback_data="home_orders",
            ),
            InlineKeyboardButton(text=text_for(lang, "💳 Ціни", "💳 Цены", "💳 Prices"), callback_data="home_prices"),
        ],
        [InlineKeyboardButton(
            text=text_for(lang, "⚙️ Допомога та налаштування", "⚙️ Помощь и настройки", "⚙️ Help & settings"),
            callback_data="home_services",
        )],
    ]
    if is_admin or user_id in get_settings().admin_telegram_ids:
        buttons.append(
            [InlineKeyboardButton(text=text_for(lang, "👑 Панель керування", "👑 Панель управления", "👑 Admin panel"),
                                  callback_data="admin_home")]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def get_user_products_menu_keyboard(user: object, lang: str = "uk") -> InlineKeyboardMarkup:
    allowed = await has_admin_access(
        user.id, getattr(user, "username", None), get_settings(), async_session_maker
    )
    keyboard = get_products_menu_keyboard(user.id, lang, is_admin=allowed)
    async with async_session_maker() as session:
        modes = await product_modes(session)
        access = await product_access(
            session, telegram_id=user.id, username=getattr(user, "username", None),
            settings=get_settings(), modes=modes,
        )
    mapping = {
        "prod_food_porn": "menu",
        "prod_manifestation": "gift",
        "prod_little_legend": "little_legend",
    }
    has_examples = access["menu"] or access["gift"]
    rows = []
    for row in keyboard.inline_keyboard:
        if row[0].callback_data == "home_examples" and not has_examples:
            continue
        product = mapping.get(row[0].callback_data)
        if product:
            mode = modes[product]
            if not access[product]:
                continue
            if mode == "test":
                row[0].text += " · 🧪 TEST"
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=managed_presentation.apply_home_labels(
        managed_storefront.apply_order(rows), lang,
    ))



def _storefront_text(lang: str, keyboard: InlineKeyboardMarkup) -> str:
    visible = {button.callback_data for row in keyboard.inline_keyboard for button in row}
    lines = [text_for(lang, "<b>Подарунки з вашою історією</b>", "<b>Подарки с вашей историей</b>",
                      "<b>Gifts with your story</b>")]
    if "prod_food_porn" in visible:
        lines.append(text_for(
            lang,
            "🍽 <b>Меню</b> · сніданок як у ресторані: улюблені страви, PDF, рецепти й список покупок.",
            "🍽 <b>Меню</b> · Завтрак как в ресторане: любимые блюда, PDF, рецепты и список покупок.",
            "🍽 <b>Menu</b> · a restaurant-style breakfast with favorite dishes, PDF, recipes and a shopping list.",
        ))
        if get_settings().menu_kids_enabled:
            lines.append(text_for(lang, "🚀 Дитяче меню · сім світів, без особистих фото.",
                                  "🚀 Детское меню · семь миров, без личных фото.",
                                  "🚀 Kids menu · seven worlds, no personal photos."))
    if "prod_manifestation" in visible:
        lines.append(text_for(
            lang, "🎁 <b>Подарунок</b> · колаж із ваших фото та бажань.",
            "🎁 <b>Подарок</b> · коллаж из ваших фото и желаний.",
            "🎁 <b>Gift</b> · a collage of your photos and wishes.",
        ))
    if "prod_little_legend" in visible:
        lines.append(text_for(
            lang, "📚 <b>Книга</b> · ілюстрована казка, у якій дитина — головний герой.",
            "📚 <b>Книга</b> · иллюстрированная сказка, в которой ребёнок — главный герой.",
            "📚 <b>Book</b> · an illustrated story starring your child.",
        ))
    if "home_examples" in visible:
        lines.append(text_for(lang, "Приклади можна переглянути без замовлення.",
                              "Примеры можно посмотреть без заказа.", "See examples without placing an order."))
    original = "\n\n".join(lines)
    return managed_presentation.home_copy(lang, original) if "prod_food_porn" in visible else original


async def _send_storefront(message: Message, user: object, lang: str, *, edit: bool = False) -> None:
    keyboard = await get_user_products_menu_keyboard(user, lang)
    copy = _storefront_text(lang, keyboard)
    if any(button.callback_data == "prod_food_porn" for row in keyboard.inline_keyboard for button in row):
        cover = product_help.ASSETS / "storefront-menu.jpg"
        if cover.is_file():
            try:
                await message.answer_photo(FSInputFile(cover), caption=copy, parse_mode="HTML", reply_markup=keyboard)
                return
            except TelegramBadRequest:
                logging.getLogger(__name__).warning("Telegram rejected the storefront photo")
    if edit:
        try:
            await message.edit_text(copy, reply_markup=keyboard, parse_mode="HTML")
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
    await message.answer(copy, reply_markup=keyboard, parse_mode="HTML")


async def _campaign_product_button(home: InlineKeyboardMarkup, user: object, product: str):
    card = CARDS[product]
    button = next((b for row in home.inline_keyboard for b in row if b.callback_data == card.action), None)
    if product == "kids_menu" and not get_settings().menu_kids_enabled:
        return None
    if product == "video" and button and not await product_available("video", user.id, getattr(user, "username", None)):
        return None
    return button


async def _send_campaign_card(message: Message, user: object, lang: str, product: str | None, code: str) -> None:
    if product not in CARDS:
        await _send_storefront(message, user, lang)
        return

    card = CARDS[product]
    home = await get_user_products_menu_keyboard(user, lang)
    button = await _campaign_product_button(home, user, product)
    if button is None:
        await _send_storefront(message, user, lang)
        return

    label = text_for(lang, *card.label) if card.label else button.text
    if card.label and "🧪 TEST" in button.text:
        label += " · 🧪 TEST"
    button = InlineKeyboardButton(text=with_icon(label, PRODUCT_ICONS[product]), callback_data=f"ad_create:{product}:{code}")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [button],
        [
            InlineKeyboardButton(text=text_for(lang, "💳 Ціни", "💳 Цены", "💳 Prices"), callback_data="campaign_prices"),
            InlineKeyboardButton(
                text=text_for(lang, "🎁 Усі подарунки", "🎁 Все подарки", "🎁 All gifts"),
                callback_data="campaign_home",
            ),
        ],
    ])
    copy = text_for(lang, *card.copy) if card.copy else _storefront_text(lang, home)
    if card.photo:
        path = product_help.ASSETS / card.photo
        if path.is_file():
            try:
                await message.answer_photo(FSInputFile(path), caption=copy, parse_mode="HTML", reply_markup=keyboard)
                return
            except TelegramBadRequest:
                logging.getLogger(__name__).warning("Telegram rejected a campaign preview")
    await message.answer(copy, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(
    F.message.chat.type == "private",
    F.data.regexp(r"^ad_create:(menu|kids_menu|gift|video|little_legend):[A-Za-z0-9_-]{16}$"),
)
async def open_campaign_product(callback: CallbackQuery, state: FSMContext) -> None:
    _, product, code = callback.data.split(":")
    user = callback.from_user
    # Recheck current visibility for buttons saved from older messages.
    lang = await preferred_language(user, state)
    home = await get_user_products_menu_keyboard(user, lang)
    if await _campaign_product_button(home, user, product) is None:
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    try:
        async with asyncio.timeout(2), async_session_maker() as session:
            await record_create_click(session, code, product, user.id, get_settings())
    except (SQLAlchemyError, TimeoutError):
        # Reporting problems must not stop somebody from creating a gift.
        logging.getLogger(__name__).warning("Could not record a campaign create click")

    action = CARDS[product].action
    if action == "prod_food_porn":
        await start_food_porn_flow(callback, state)
    elif action == "prod_manifestation":
        await start_manifestation_flow(callback, state)
    else:
        from app.bot.handlers.little_legend import open_little_legend

        await open_little_legend(callback)


@router.callback_query(F.message.chat.type == "private", F.data == "campaign_home")
async def campaign_home(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    lang = await preferred_language(callback.from_user, state)
    await _send_storefront(callback.message, callback.from_user, lang)


@router.callback_query(F.message.chat.type == "private", F.data.regexp(r"^ad_lang:(uk|ru|en):[A-Za-z0-9_-]{16}$"))
async def set_campaign_language(callback: CallbackQuery, state: FSMContext) -> None:
    _, lang, code = callback.data.split(":")
    await callback.answer()
    product = None
    try:
        async with asyncio.timeout(2), async_session_maker() as session:
            product = await campaign_product(session, code)
    except (SQLAlchemyError, TimeoutError):
        logging.getLogger(__name__).warning("Could not read the advertising destination")
    # The choice belongs to this button, not to a mutable 'last campaign' field.
    # Only the UI preference changes; the order's current step and data remain.
    await state.update_data(ui_lang=lang, lang_selected=True)
    await _send_campaign_card(callback.message, callback.from_user, lang, product, code)


def language_menu(campaign_code: str | None = None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                text=label, callback_data=f"ad_lang:{code}:{campaign_code}" if campaign_code else f"ui_lang:{code}",
            )]
            for code, label in (("uk", "🇺🇦 Українська"), ("ru", "🇷🇺 Русский"), ("en", "🇬🇧 English"))
        ]
    )


async def preferred_language(user: object, state: FSMContext) -> str:
    current = (await state.get_data()).get("ui_lang")
    if current in {"uk", "ru", "en"}:
        return current
    async with async_session_maker() as session:
        customer = await CustomerRepository(session).by_telegram_id(user.id)
    return customer.language.value if customer else language_for(user)


async def _saved_start_language(user: object, data: dict) -> str | None:
    lang = data.get("ui_lang") if data.get("lang_selected") else None
    if lang not in {"uk", "ru", "en"}:
        async with async_session_maker() as session:
            customer = await CustomerRepository(session).by_telegram_id(user.id)
        lang = customer.language.value if customer else None
    return lang if lang in {"uk", "ru", "en"} else None


async def _show_language_choice(message: Message, *, campaign_code: str | None = None) -> None:
    await message.answer(
        "Вітаємо 💛 / Добро пожаловать 💛 / Welcome 💛\n\nМова / Язык / Language:",
        reply_markup=language_menu(campaign_code),
    )


async def _start_language_choice(message: Message, state: FSMContext) -> None:
    await state.clear()
    await _show_language_choice(message)


@router.message(StorefrontCommand("start", magic=F.args.is_(None)))
@router.message(F.text.in_({"🏠 Головне меню", "🏠 Главное меню", "🏠 Main menu", "⬅️ Назад до продуктів"}))
async def cmd_start(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return
    data = await state.get_data()
    if get_user_lock(message.from_user.id).locked():
        await message.answer(text_for(data.get("ui_lang", data.get("lang", "uk")),
                                      "⏳ Зачекайте завершення поточного кроку.",
                                      "⏳ Дождитесь завершения текущего шага.",
                                      "⏳ Please wait for the current step to finish."))
        return
    selected = data.get("lang_selected", False)
    is_start = (getattr(message, "text", "") or "").strip().split("@", 1)[0].lower() == "/start"
    if is_start:
        if getattr(getattr(message, "chat", None), "type", "private") != "private":
            await _start_language_choice(message, state)
            return
        lang = await _saved_start_language(message.from_user, data)
        if lang is None:
            await _start_language_choice(message, state)
            return
        selected = True
    else:
        lang = await preferred_language(message.from_user, state)
    await state.clear()
    await state.update_data(ui_lang=lang, lang_selected=selected)
    if data.get("pending_food") or not is_start:
        await message.answer(text_for(lang, "🏠 Головне меню", "🏠 Главное меню", "🏠 Main menu"),
                             reply_markup=ReplyKeyboardRemove())
    await _send_storefront(message, message.from_user, lang)


@router.callback_query(F.data == "back_to_products")
async def callback_back_to_products(callback: CallbackQuery, state: FSMContext) -> None:
    if get_user_lock(callback.from_user.id).locked():
        await callback.answer("⏳ Зачекайте / Подождите / Please wait", show_alert=True)
        return
    selected = (await state.get_data()).get("lang_selected", False)
    lang = await preferred_language(callback.from_user, state)
    await state.clear()
    await state.update_data(ui_lang=lang, lang_selected=selected)
    await _send_storefront(callback.message, callback.from_user, lang, edit=True)
    await callback.answer()


@router.callback_query(F.data == "choose_language")
async def choose_language(callback: CallbackQuery) -> None:
    await callback.message.answer("Мова / Язык / Language:", reply_markup=language_menu())
    await callback.answer()


@router.callback_query(F.data.startswith("ui_lang:"))
async def set_ui_language(callback: CallbackQuery, state: FSMContext) -> None:
    lang = (callback.data or "").removeprefix("ui_lang:")
    if lang not in {"uk", "ru", "en"}:
        await callback.answer("Unknown language", show_alert=True)
        return
    await state.update_data(ui_lang=lang, lang=lang, lang_selected=True)
    async with async_session_maker() as session:
        customer = await CustomerRepository(session).by_telegram_id(callback.from_user.id)
        if customer:
            customer.language = Language(lang)
            await session.commit()
    await _send_storefront(callback.message, callback.from_user, lang)
    await callback.answer()


@router.callback_query(F.data == "home_prices")
@router.callback_query(F.message.chat.type == "private", F.data == "campaign_prices")
async def show_prices(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await preferred_language(callback.from_user, state)
    await callback.answer()
    try:
        async with async_session_maker() as session:
            copy = await render_prices(
                session, lang, settings=get_settings(), telegram_id=callback.from_user.id,
                username=getattr(callback.from_user, "username", None),
            )
    except SQLAlchemyError:
        logging.getLogger(__name__).warning("Could not load the public price list")
        copy = text_for(
            lang, "Не вдалося завантажити ціни. Спробуйте ще раз.",
            "Не удалось загрузить цены. Попробуйте ещё раз.", "Could not load prices. Please try again.",
        )
    await callback.message.answer(
        copy,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=text_for(lang, "⬅️ На головну", "⬅️ На главную", "⬅️ Home"),
                callback_data="campaign_home" if callback.data == "campaign_prices" else "back_to_products",
            )],
        ]),
    )


@router.callback_query(F.data == "home_services")
async def home_services(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await preferred_language(callback.from_user, state)
    buttons = [
        [InlineKeyboardButton(
            text=text_for(lang, "❓ Як це працює", "❓ Как это работает", "❓ How it works"),
            callback_data="home_instruction",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "💬 Підтримка", "💬 Поддержка", "💬 Support"),
            callback_data="home_support",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🌐 Мова", "🌐 Язык", "🌐 Language"),
            callback_data="choose_language",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🎁 Запросити друга", "🎁 Пригласить друга", "🎁 Invite a friend"),
            callback_data="home_referral",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "⬅️ На головну", "⬅️ На главную", "⬅️ Home"),
            callback_data="back_to_products",
        )],
    ]
    await callback.message.answer(
        text_for(
            lang,
            "⚙️ <b>Допомога та налаштування</b>\nОберіть потрібний розділ.",
            "⚙️ <b>Помощь и настройки</b>\nВыберите нужный раздел.",
            "⚙️ <b>Help & settings</b>\nChoose a section.",
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(F.chat.type == "private", StorefrontCommand("examples"))
@router.message(F.chat.type == "private", StorefrontCommand("start", magic=F.args == "examples"))
async def open_examples_command(message: Message, state: FSMContext) -> None:
    """Open the gallery even when the latest keyboard in chat predates the storefront."""
    if message.from_user is None:
        return
    lang = await preferred_language(message.from_user, state)
    await _send_storefront_examples(message, message.from_user, lang)


@router.callback_query(F.data == "home_examples")
async def show_storefront_examples(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await preferred_language(callback.from_user, state)
    await callback.answer()
    await _send_storefront_examples(callback.message, callback.from_user, lang)


async def _send_storefront_examples(message: Message, user: object, lang: str) -> None:
    home = await get_user_products_menu_keyboard(user, lang)
    visible = {button.callback_data for row in home.inline_keyboard for button in row}
    choices = [
        ("prod_food_porn", "menu", ("🍽 Меню", "🍽 Меню", "🍽 Menu")),
        ("prod_manifestation", "gift", ("🎁 Колаж", "🎁 Коллаж", "🎁 Collage")),
    ]
    visible_choices = [(product, label) for action, product, label in choices if action in visible]
    rows = [
        [InlineKeyboardButton(text=text_for(lang, *label), callback_data=f"help_demo:{product}")]
        for product, label in visible_choices
    ]
    pictures = [
        (path, text_for(lang, *label)) for product, label in visible_choices
        if (path := product_help.ASSETS / f"{product}.jpg").is_file()
    ]
    sent_album = False
    if len(pictures) == 2:
        try:
            await message.answer_media_group(media=[
                InputMediaPhoto(media=FSInputFile(path), caption=label) for path, label in pictures
            ])
            sent_album = True
        except TelegramBadRequest:
            logging.getLogger(__name__).warning("Telegram rejected the storefront album")
    if not sent_album:
        for path, label in pictures:
            try:
                await message.answer_photo(FSInputFile(path), caption=label)
            except TelegramBadRequest:
                logging.getLogger(__name__).warning("Telegram rejected a storefront example")
    copy = text_for(lang, "<b>Готові приклади</b>\nОберіть продукт, щоб побачити більше й дізнатися, як замовити.",
                    "<b>Готовые примеры</b>\nВыберите продукт, чтобы увидеть больше и узнать, как заказать.",
                    "<b>Finished examples</b>\nChoose a product for more examples and ordering steps.") if rows else text_for(
        lang, "Прикладів поки немає.", "Примеров пока нет.", "No examples available yet.",
    )
    rows.append([InlineKeyboardButton(text=text_for(lang, "⬅️ На головну", "⬅️ На главную", "⬅️ Home"),
                                      callback_data="back_to_products")])
    await message.answer(copy, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")


@router.callback_query(F.data.in_({"home_instruction", "home_faq"}))
async def show_instruction(callback: CallbackQuery, state: FSMContext) -> None:
    # Keep previously sent FAQ buttons working without exposing a duplicate entry.
    lang = await preferred_language(callback.from_user, state)
    await callback.answer()
    await callback.message.answer(
        text_for(lang, *product_help.INDEX),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=text_for(lang, "🍽 Меню · приклад", "🍽 Меню · пример", "🍽 Menu · example"),
                callback_data="help_demo:menu",
            )],
            [InlineKeyboardButton(
                text=text_for(lang, "🎁 Подарунок · приклад", "🎁 Подарок · пример", "🎁 Gift · example"),
                callback_data="help_demo:gift",
            )],
            [InlineKeyboardButton(
                text=text_for(lang, "⬅️ Допомога", "⬅️ Помощь", "⬅️ Help"),
                callback_data="home_services",
            )],
        ]),
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({"help_demo:menu", "help_demo:gift"}))
async def show_product_guide(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await preferred_language(callback.from_user, state)
    await callback.answer()
    menu = callback.data == "help_demo:menu"
    allowed = await product_available("menu" if menu else "gift", callback.from_user.id, getattr(callback.from_user, "username", None))
    if menu:
        copy = text_for(lang, *product_help.MENU)
        if get_settings().menu_kids_enabled:
            copy += text_for(lang, *product_help.KIDS)
        product_button = InlineKeyboardButton(
            text=text_for(lang, "🍽 Створити меню", "🍽 Создать меню", "🍽 Create a menu"),
            callback_data="prod_food_porn",
        )
    else:
        copy = text_for(lang, *product_help.GIFT)
        if allowed and await product_available("video", callback.from_user.id, getattr(callback.from_user, "username", None)):
            copy += text_for(lang, *product_help.VIDEO)
        product_button = InlineKeyboardButton(
            text=text_for(lang, "🎁 Створити подарунок", "🎁 Создать подарок", "🎁 Create a gift"),
            callback_data="prod_manifestation",
        )
    rows = [[product_button]] if allowed else []
    product = "menu" if menu else "gift"
    pictures = product_help.gallery(product, kids_enabled=menu and get_settings().menu_kids_enabled)
    if len(pictures) >= 2:
        rows.append([InlineKeyboardButton(
            text=text_for(
                lang, f"🖼 Усі приклади · {len(pictures)}",
                f"🖼 Все примеры · {len(pictures)}", f"🖼 All examples · {len(pictures)}",
            ),
            callback_data=f"help_gallery:{product}",
        )])
    rows.append([InlineKeyboardButton(
        text=text_for(lang, "⬅️ До прикладів", "⬅️ К примерам", "⬅️ Back to examples"),
        callback_data="home_instruction",
    )])
    keyboard = InlineKeyboardMarkup(inline_keyboard=rows)
    sample = product_help.ASSETS / ("menu.jpg" if menu else "gift.jpg")
    if sample.is_file():
        try:
            await callback.message.answer_photo(
                FSInputFile(sample), caption=copy, parse_mode="HTML", reply_markup=keyboard,
            )
            return
        except TelegramBadRequest:
            logging.getLogger(__name__).warning("Telegram rejected a bundled help example")
    await callback.message.answer(copy, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(F.data.in_({"help_gallery:menu", "help_gallery:gift"}))
async def show_product_gallery(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await preferred_language(callback.from_user, state)
    await callback.answer()
    product = "menu" if callback.data == "help_gallery:menu" else "gift"
    pictures = product_help.gallery(
        product, kids_enabled=product == "menu" and get_settings().menu_kids_enabled,
    )
    sent = False
    try:
        if len(pictures) >= 2:
            await callback.message.answer_media_group(media=[
                InputMediaPhoto(media=FSInputFile(path), caption=text_for(lang, *title))
                for path, title in pictures[:10]
            ])
            sent = True
        elif pictures:
            path, title = pictures[0]
            await callback.message.answer_photo(FSInputFile(path), caption=text_for(lang, *title))
            sent = True
    except TelegramBadRequest:
        logging.getLogger(__name__).warning("Telegram rejected a bundled help gallery")
    await callback.message.answer(
        text_for(
            lang, "Натисніть фото, щоб збільшити.", "Нажмите на фото, чтобы увеличить.", "Tap a photo to enlarge it.",
        ) if sent else text_for(
            lang, "Приклади зараз недоступні.", "Примеры сейчас недоступны.", "Examples are unavailable right now.",
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=text_for(lang, "⬅️ До кроків", "⬅️ К шагам", "⬅️ Back to steps"),
                callback_data=f"help_demo:{product}",
            )],
        ]),
    )


@router.callback_query(F.data == "home_support")
async def show_support(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await preferred_language(callback.from_user, state)
    await callback.message.answer(
        text_for(
            lang,
            "💬 Опишіть проблему одним повідомленням і додайте скріншот. Адміністратор побачить ваш Telegram ID:",
            "💬 Опишите проблему одним сообщением и приложите скриншот. Администратор увидит ваш Telegram ID:",
            "💬 Describe the issue in one message and attach a screenshot. The administrator will see your Telegram ID:",
        ) + f" <code>{callback.from_user.id}</code>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 В начало", callback_data="back_to_products")]
        ]),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "home_referral")
async def show_referral(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await preferred_language(callback.from_user, state)
    bot = await callback.bot.get_me()
    link = f"https://t.me/{bot.username}?start=ref_{callback.from_user.id}"
    await callback.message.answer(
        text_for(
            lang,
            "🎁 Поділіться посиланням із другом:",
            "🎁 Поделитесь ссылкой с другом:",
            "🎁 Share this link with a friend:",
        ) + f"\n<code>{link}</code>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 В начало", callback_data="back_to_products")]
        ]),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(F.contact)
async def receive_contact(
    message: Message, state: FSMContext, session_factory: async_sessionmaker[AsyncSession] = None
) -> None:
    if message.from_user is None or message.contact is None:
        return
    if message.contact.user_id != message.from_user.id:
        await message.answer("Пожалуйста, поделитесь своим контактом через кнопку.")
        return

    phone = message.contact.phone_number
    if not phone.startswith("+"):
        phone = "+" + phone

    is_ukrainian_number = phone.startswith("+380")
    currency = get_settings().currency
    lang = "uk" if phone.startswith("+380") else "ru" if phone.startswith("+7") else "en"
    chosen = (await state.get_data()).get("ui_lang")
    if (await state.get_data()).get("lang_selected") and chosen in {"uk", "ru", "en"}:
        lang = chosen

    async with async_session_maker() as session:
        customer_repo = CustomerRepository(session)
        await customer_repo.register(
            telegram_user_id=message.from_user.id,
            phone=phone,
            name=message.from_user.full_name or "Client",
            language=Language(lang),
            country="Ukraine" if is_ukrainian_number else "International",
            city="Not provided",
        )

    await state.update_data(phone=phone, currency=currency, lang=lang, ui_lang=lang)

    if (await state.get_data()).get("pending_food"):
        await state.update_data(pending_food=False)
        await message.answer(
            text_for(
                lang,
                "Дякую! Створімо гастрономічний подарунок 🍷",
                "Спасибо! Создадим гастрономический подарок 🍷",
                "Thank you! Let's make a food gift 🍷",
            ),
            reply_markup=ReplyKeyboardRemove(),
        )
        await _send_food_start(message, state)
        return

    text = text_for(lang, "Мову встановлено 💛", "Язык установлен 💛", "Language selected 💛")
    await message.answer(text, parse_mode="HTML", reply_markup=ReplyKeyboardRemove())
    await _send_storefront(message, message.from_user, lang)


@router.callback_query(F.data == "prod_manifestation")
async def start_manifestation_flow(callback: CallbackQuery, state: FSMContext) -> None:
    if not await product_available("gift", callback.from_user.id, getattr(callback.from_user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    await start_wallpaper_from_start(
        callback.message,
        state,
        user_id=callback.from_user.id,
        lang=await preferred_language(callback.from_user, state),
    )
    await callback.answer()


@router.message(WallpaperStates.waiting_for_photo, F.text == "⬅️ Назад до меню")
async def cancel_wallpaper_flow(message: Message, state: FSMContext) -> None:
    selected = (await state.get_data()).get("lang_selected", False)
    lang = await preferred_language(message.from_user, state)
    await state.clear()
    await state.update_data(ui_lang=lang, lang_selected=selected)
    await _send_storefront(message, message.from_user, lang)


@router.callback_query(F.data == "prod_food_porn")
async def start_food_porn_flow(callback: CallbackQuery, state: FSMContext) -> None:
    if not await product_available("menu", callback.from_user.id, getattr(callback.from_user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    async with async_session_maker() as session:
        customer_repo = CustomerRepository(session)
        customer = await customer_repo.by_telegram_id(callback.from_user.id)
    if customer is None:
        await state.update_data(pending_food=True)
        lang = await preferred_language(callback.from_user, state)
        await callback.message.answer(
            text_for(
                lang,
                "Для замовлення меню потрібен ваш контакт. Поділіться ним, будь ласка.",
                "Для заказа меню нужен ваш контакт. Поделитесь им, пожалуйста.",
                "Please share your contact to order a food gift.",
            ),
            reply_markup=get_phone_keyboard(lang),
        )
        await callback.answer()
        return
    await _send_food_start(callback.message, state, customer=customer)
    await callback.answer()


async def _send_food_start(message: Message, state: FSMContext, customer=None) -> None:
    """Open meal selection without creating a draft."""
    if customer is None:
        async with async_session_maker() as session:
            customer = await CustomerRepository(session).by_telegram_id(
                message.from_user.id
            )

    if customer is None:
        await message.answer(
            "Не вдалося знайти ваш профіль. Спробуйте /start ще раз."
        )
        return

    language = getattr(customer, "language", "ru")
    language = getattr(language, "value", language) or "ru"

    await begin_menu_setup(message, state, customer, language)
