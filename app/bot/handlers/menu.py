"""
==========================================================
FOOD_PORN

Module: Menu Workflow Handlers (Enterprise Dashboard)
Layer: Telegram Interface

Responsibilities:
    - Premium interactive dashboard for menu management
    - Dynamic dish addition with real-time database persistence
    - Seamless photo uploads (cover, spread)
    - Integration with background processing pipeline and user history
    - Interactive gift delivery with spoilers and chef mode webapp integration
==========================================================
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from html import escape as escape_title
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Command, CommandObject
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    WebAppInfo,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers.wallpaper import text_for
from app.bot.helpers import current_customer
from app.bot.menu_customer_ui import completed_order_keyboard, completed_order_text
from app.bot.portrait_review_ui import (
    GROUPS,
    appearance_keyboard,
    gallery_keyboard,
    look_label,
    look_text,
    option_keyboard,
    preset_keyboard,
    summary_keyboard,
)
from app.config import Settings, get_settings
from app.crm import menu_archive, menu_archive_read
from app.crm.ad_drafts import attribute_approved_menu
from app.database import async_session_maker
from app.database.models import Customer, FileKind, ItemCategory, Menu, MenuStatus
from app.database.repositories import MenuRepository
from app.services import managed_menu_steps, managed_presentation
from app.services.button_icons import DISH_ICONS, FORMAT_ICONS, KIDS_WORLD_ICONS, with_icon
from app.services.cuisine_catalog import CUISINES, cuisine_menu
from app.services.kids_menu import (
    COMIC_WORLD_KEYS,
    THEMES,
    KidsMenuContentError,
    clean_display_name,
    kids_content_message,
    kids_input_example,
    kids_photo_fields_empty,
    kids_text,
    kids_theme,
    validate_kids_item,
    validate_kids_items,
)
from app.services.menu_delivery import (
    MenuDeliveryUnavailable,
    paid_menu_document,
    paid_menu_documents,
)
from app.services.menu_editorial import TREATMENTS
from app.services.menu_format import FORMAT_LABELS, MENU_FORMATS
from app.services.menu_photo_consent import (
    accept_menu_photo_consent,
    menu_consent_copy,
    menu_photo_consent_valid,
    menu_photo_fingerprint,
)
from app.services.menu_portrait_guard import (
    MenuPortraitUnavailable,
    portrait_waiting_text,
    rejected_portrait_copy,
    rejected_portrait_role,
    require_menu_scene,
)
from app.services.menu_premium import portrait_prompt
from app.services.menu_recipe_cache import split_recipe_work
from app.services.menu_reprint import reprint_paid_menu
from app.services.menu_studio import MenuStudio
from app.services.menu_wizard import (
    display_dish_title,
    is_cocoa_drink,
    meal_label,
    parse_menu_plan,
)
from app.services.portrait_appearance import OPTIONS, PRESETS
from app.services.portrait_review_store import PortraitReviewStore
from app.services.portrait_revision import PortraitRevisionService
from app.services.shopping import aggregate_shopping_list
from app.services.storage import InvalidImageError, PhotoTransferUnavailable, StorageService
from app.workers.menu_pipeline import MenuPipeline

logger = logging.getLogger(__name__)
router = Router(name="menu")


async def _photo_status_notice(message: Message, text: str) -> None:
    """An unreachable Telegram sendMessage must not abort photo persistence."""
    try:
        await asyncio.wait_for(message.answer(text), timeout=8)
    except (TelegramNetworkError, TimeoutError):
        logger.warning("Menu photo status notice timed out; continuing to save image")



class PremiumMenuStates(StatesGroup):
    waiting_for_look_note = State()
    waiting_for_kids_name = State()
    waiting_for_dish_list = State()
    waiting_for_cover = State()
    waiting_for_spread = State()


async def begin_menu_entry(
        state: FSMContext,
        menu_id: int,
        category: ItemCategory = ItemCategory.MAIN,
) -> None:
    """Compatibility entry used by older integrations."""
    await state.set_state(PremiumMenuStates.waiting_for_dish_list)
    await state.update_data(menu_id=menu_id, category=category.value)


class MenuAction(CallbackData, prefix="menu"):
    action: str
    menu_id: int
    category: str | None = None


class LegacyMenuSetupAction(CallbackData, prefix="menu_setup"):
    """Decode buttons left in chats by the previous step-by-step wizard."""

    action: str
    value: str | None = None


async def begin_menu_setup(
        message: Message,
        state: FSMContext,
        customer: Customer,
        language: str = "ru",
) -> None:
    """Start with a meal choice, before allocating a new order."""
    await state.set_state(None)
    await state.update_data(ui_lang=language, menu_id=None)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=text_for(language, "☀️ Сніданки", "☀️ Завтраки", "☀️ Breakfasts"),
            callback_data="menu_new:breakfast",
        )],
        [InlineKeyboardButton(
            text=text_for(language, "🌙 Вечері", "🌙 Ужины", "🌙 Dinners"),
            callback_data="menu_new:dinner",
        )],
        [InlineKeyboardButton(
            text=text_for(language, "⬅️ Назад", "⬅️ Назад", "⬅️ Back"),
            callback_data="back_to_products",
        )],
    ])
    if get_settings().menu_kids_enabled:
        keyboard.inline_keyboard.insert(-1, [InlineKeyboardButton(
            text=text_for(language, "🚀 Дитяче меню", "🚀 Детское меню", "🚀 Kids menu"),
            callback_data="kids_new:themes",
        )])
    override = managed_presentation.label(language, "meal_title")
    await message.answer(
        f"🍽️ <b>{escape_title(override)}</b>" if override else text_for(
            language,
            "🍽️ <b>Який прийом їжі перетворимо на подію?</b>",
            "🍽️ <b>Какой приём пищи превратим в событие?</b>",
            "🍽️ <b>Which meal are we making special?</b>",
        ),
        reply_markup=keyboard, parse_mode="HTML",
    )


def _kids_worlds(language, order_id: int | None = None) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for theme, (title, _, _) in THEMES.items():
        data = f"kids_new:{theme}" if order_id is None else MenuAction(
            action="kids_theme", menu_id=order_id, category=theme,
        ).pack()
        builder.button(text=with_icon(kids_text(language, title), KIDS_WORLD_ICONS[theme]), callback_data=data)
    back = "prod_food_porn" if order_id is None else MenuAction(action="view", menu_id=order_id).pack()
    builder.button(text=kids_text(language, ("⬅️ Назад", "⬅️ Назад", "⬅️ Back")), callback_data=back)
    builder.adjust(1)
    return builder.as_markup()


def _kids_name_prompt(language, menu_id: int) -> tuple[str, InlineKeyboardMarkup]:
    return kids_text(language, (
        "Як підписати меню? Напишіть ім’я або прізвисько. Фото не потрібне.",
        "Как подписать меню? Введите имя или прозвище. Фото не нужно.",
        "Whose menu is it? Enter a name or nickname. No photos needed.",
    )), InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=kids_text(language, ("⏭️ Без імені", "⏭️ Без имени", "⏭️ No name")),
        callback_data=MenuAction(action="kids_skip_name", menu_id=menu_id).pack(),
    )]])


def _is_private(callback: CallbackQuery) -> bool:
    return isinstance(callback.message, Message) and callback.message.chat.type == "private"


@router.callback_query(F.data.startswith("kids_new:"))
async def begin_kids_menu(
    callback: CallbackQuery, state: FSMContext, session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    if not _is_private(callback):
        await callback.answer("Откройте личный чат с ботом.", show_alert=True)
        return
    if not settings.menu_kids_enabled:
        await callback.answer("Детское меню пока недоступно.", show_alert=True)
        return
    from app.services.settings_service import product_available

    if not await product_available("menu", callback.from_user.id, getattr(callback.from_user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    theme = callback.data.split(":", 1)[1]
    async with session_factory() as session:
        customer = await current_customer(session, callback.from_user.id)
        if customer is None:
            await callback.answer("Сначала выполните /start.", show_alert=True)
            return
        language = customer.language
        if theme == "themes":
            await state.clear()
            await callback.answer()
            await callback.message.edit_text(
                kids_text(language, ("Виберіть світ: казковий або коміксний 🦸", "Выберите мир: сказочный или комиксный 🦸", "Choose a fairy-tale or comic world 🦸")),
                reply_markup=_kids_worlds(language),
            )
            return
        if theme not in THEMES:
            await callback.answer("Неизвестная тема.", show_alert=True)
            return
        menu = await MenuRepository(session).create(customer, meal_period="full_day", visual_style=theme)
    await state.set_state(PremiumMenuStates.waiting_for_kids_name)
    await state.update_data(menu_id=menu.id, ui_lang=str(language))
    await callback.answer()
    prompt, keyboard = _kids_name_prompt(language, menu.id)
    await callback.message.edit_text(prompt, reply_markup=keyboard)


@router.callback_query(MenuAction.filter(F.action.in_({"kids_choose_theme", "kids_theme", "kids_name", "kids_skip_name"})))
async def edit_kids_options(
    callback: CallbackQuery, callback_data: MenuAction, state: FSMContext,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if not _is_private(callback):
        await callback.answer("Откройте личный чат с ботом.", show_alert=True)
        return
    action = callback_data.action
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(callback_data.menu_id, full=True, for_update=True)
        if (not _owned_by(menu, callback.from_user.id) or not kids_theme(menu)
                or menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid):
            await callback.answer("Детское меню недоступно для изменений.", show_alert=True)
            return
        language = menu.customer.language
        if action == "kids_theme":
            if callback_data.category not in THEMES:
                await callback.answer("Неизвестная тема.", show_alert=True)
                return
            await repo.set_premium_preferences(menu.id, visual_style=callback_data.category)
            menu = await repo.get(menu.id, full=True)
        elif action == "kids_skip_name":
            if (await state.get_data()).get("menu_id") != menu.id:
                await callback.answer("Откройте настройки этого заказа ещё раз.", show_alert=True)
                return
            await repo.set_premium_preferences(menu.id, kids_display_name=None)
            menu = await repo.get(menu.id, full=True)
    await callback.answer()
    if action == "kids_choose_theme":
        await callback.message.edit_text(
            kids_text(language, ("Виберіть світ: казковий або коміксний 🦸", "Выберите мир: сказочный или комиксный 🦸", "Choose a fairy-tale or comic world 🦸")),
            reply_markup=_kids_worlds(language, menu.id),
        )
        return
    if action == "kids_name":
        await state.set_state(PremiumMenuStates.waiting_for_kids_name)
        await state.update_data(menu_id=menu.id, ui_lang=str(language))
        prompt, keyboard = _kids_name_prompt(language, menu.id)
        await callback.message.edit_text(prompt, reply_markup=keyboard)
        return
    await state.set_state(None)
    await callback.message.answer(format_premium_dashboard(menu), reply_markup=build_dashboard_kb(menu))


@router.message(PremiumMenuStates.waiting_for_kids_name, F.chat.type == "private")
async def receive_kids_name(
    message: Message, state: FSMContext, session_factory: async_sessionmaker[AsyncSession],
) -> None:
    data = await state.get_data()
    language = data.get("ui_lang", "ru")
    if not data.get("menu_id"):
        await state.clear()
        return
    try:
        name = clean_display_name(message.text or "")
    except ValueError:
        prompt, keyboard = _kids_name_prompt(language, data["menu_id"])
        await message.answer(prompt, reply_markup=keyboard)
        return
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(data["menu_id"], full=True, for_update=True)
        if (not _owned_by(menu, message.from_user.id) or not kids_theme(menu)
                or menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid):
            await state.clear()
            return
        await repo.set_premium_preferences(menu.id, kids_display_name=name)
        menu = await repo.get(menu.id, full=True)
    await state.set_state(None)
    await message.answer(format_premium_dashboard(menu), reply_markup=build_dashboard_kb(menu))


def _kids_ready(menu: Menu) -> bool:
    return any(item.title != "—" for item in menu.items) and (
        kids_photo_fields_empty(menu) if kids_theme(menu) else bool(menu.cover_photo_path and menu.spread_photo_path)
    )


@router.callback_query(F.data.in_(["menu_new:breakfast", "menu_new:dinner"]))
async def create_meal_menu(
        callback: CallbackQuery,
        state: FSMContext,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Create one owned draft only after the customer chooses the meal."""
    from app.services.settings_service import product_available

    if not await product_available("menu", callback.from_user.id, getattr(callback.from_user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    meal = callback.data.split(":", 1)[1]
    plan = managed_menu_steps.current_plan()
    plan = plan.for_meal(meal) if plan else None
    stage = plan.entry_stage if plan else None
    async with session_factory() as session:
        customer = await current_customer(session, callback.from_user.id)
        if customer is None:
            await callback.answer("Сначала выполните /start", show_alert=True)
            return
        repo = MenuRepository(session)
        created = await repo.create(
            customer, meal_period=meal,
            visual_style=(
                ("light" if meal == "breakfast" else "dark") if plan and "appearance" not in plan.choices
                else ("premium_light" if meal == "breakfast" else "premium_dark")
            ),
            managed_menu_step=stage,
            managed_photo_first=plan.photo_first if plan else None,
            managed_dish_entry="cuisine" if plan and plan.prefers_cuisine else None,
        )
        lang = getattr(customer.language, "value", customer.language) or "ru"
        if plan and not stage:
            created = await repo.get(created.id, full=True)
    await state.set_state(None)
    await state.update_data(menu_id=created.id)
    first, _ = managed_menu_steps.transition(stage)
    await callback.answer()
    if plan and plan.intro:
        await _send_managed_intro(callback.message, created.id, plan.intro, lang)
    if plan and first is None:
        await callback.message.answer(format_premium_dashboard(created), reply_markup=build_dashboard_kb(created),
                                      parse_mode="HTML")
        return
    if first == "appearance":
        await _show_treatment(callback.message, created, language=lang)
        return
    await _show_menu_mood(callback.message, created.id, language=lang)


async def _send_managed_intro(message: Message, menu_id: int, intro: tuple[str, str], language: str) -> None:
    kind, value = intro
    try:
        if kind == "text":
            await message.answer(value, parse_mode=None, link_preview_options=LinkPreviewOptions(is_disabled=True))
        elif kind == "file":
            await message.answer(
                text_for(language, "Приклад готового меню", "Пример готового меню", "Example menu"),
                parse_mode=None, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text=with_icon(value, "📎"), callback_data=MenuAction(
                        action="managed_sample", menu_id=menu_id,
                    ).pack()),
                ]]),
            )
    except (TelegramAPIError, OSError):
        logging.getLogger(__name__).warning("Managed menu intro unavailable; continuing intake")


@router.callback_query(F.message.chat.type == "private", MenuAction.filter(F.action == "managed_sample"))
async def send_managed_menu_sample(
    callback: CallbackQuery, callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
        if not _owned_by(menu, callback.from_user.id):
            await callback.answer("Заказ не найден.", show_alert=True)
            return
        language = getattr(menu.customer.language, "value", menu.customer.language)
    sample = Path(__file__).resolve().parents[1] / "help_assets" / "menu-light-spread.jpg"
    try:
        await callback.message.answer_document(FSInputFile(sample, filename="Food-Porn-menu-example.jpg"))
    except (TelegramAPIError, OSError):
        await callback.answer(text_for(language, "Файл тимчасово недоступний.", "Файл временно недоступен.",
                                       "This file is temporarily unavailable."), show_alert=True)
        return
    await callback.answer()


async def _show_menu_mood(message: Message, menu_id: int, *, language: str = "ru") -> None:
    title = managed_presentation.label(language, "mood_title") or "Выберите настроение меню"
    await message.answer(
        f"🎭 <b>{escape_title(title)}</b>\n\nОдежду, интерьер, позы и оформление система подберёт сама.",
        reply_markup=_menu_mood_keyboard(menu_id),
        parse_mode="HTML",
    )


def _menu_mood_keyboard(menu_id: int) -> InlineKeyboardMarkup:
    choices = (
        ("🏡 Семейное", "family"),
        ("💕 Романтическое", "romantic"),
        ("🔥 Горячее — эстетично", "sensual"),
        ("🥂 Праздничное", "festive"),
        ("🎈 Игривое", "playful"),
    )
    builder = InlineKeyboardBuilder()
    for title, mood in choices:
        builder.button(
            text=title,
            callback_data=MenuAction(action="set_mood", menu_id=menu_id, category=mood),
        )
    builder.adjust(1)
    return builder.as_markup()


@router.callback_query(MenuAction.filter(F.action == "set_mood"))
async def select_menu_mood(
        callback: CallbackQuery,
        callback_data: MenuAction,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Persist the mood, then offer a single primary dish-entry action."""
    mood = callback_data.category
    if mood not in ("family", "romantic", "sensual", "festive", "playful"):
        await callback.answer("Неизвестная тематика.", show_alert=True)
        return
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(callback_data.menu_id, full=True, for_update=True)
        if not _owned_by(menu, callback.from_user.id):
            await callback.answer("Заказ не найден.", show_alert=True)
            return
        current, next_step = managed_menu_steps.transition(getattr(menu, "managed_menu_step", None))
        if current and current != "mood":
            await callback.answer("Используйте кнопки текущего шага.", show_alert=True)
            return
        try:
            changes = {"managed_menu_step": next_step} if current else {}
            await repo.set_premium_preferences(menu.id, menu_mood=mood, **changes)
        except ValueError:
            await callback.answer("Готовый заказ нельзя изменить.", show_alert=True)
            return
        menu = await repo.get(menu.id, full=True)
    await callback.answer("Тематика сохранена")
    if next_step == "appearance_final" or (not current and menu.visual_style not in TREATMENTS):
        await _show_treatment(callback.message, menu)
        return
    await callback.message.answer(
        format_premium_dashboard(menu),
        reply_markup=build_dashboard_kb(menu), parse_mode="HTML",
    )


async def _show_treatment(message: Message, menu: Menu, *, language: str | None = None) -> None:
    language = language or str(menu.customer.language)
    choices = (
        ("light", text_for(language, "☀️ Світла", "☀️ Светлая", "☀️ Light")),
        ("dark", text_for(language, "🌙 Темна", "🌙 Тёмная", "🌙 Dark")),
        ("color", text_for(language, "🎨 Кольорова", "🎨 Цветная", "🎨 Color")),
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=MenuAction(
            action="set_treatment", menu_id=menu.id, category=treatment,
        ).pack())] for treatment, label in choices
    ])
    override = managed_presentation.label(language, "appearance_title")
    if override:
        await message.answer(override, reply_markup=keyboard, parse_mode=None)
        return
    await message.answer(text_for(
        language, "Яке оформлення вам до вподоби?", "Какое оформление вам нравится?", "Choose a look for your menu.",
    ), reply_markup=keyboard)


@router.callback_query(MenuAction.filter(F.action.in_({"choose_treatment", "set_treatment"})))
async def select_menu_treatment(
    callback: CallbackQuery, callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(callback_data.menu_id, full=True, for_update=True)
        if not _owned_by(menu, callback.from_user.id):
            await callback.answer("Заказ не найден.", show_alert=True)
            return
        if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid:
            await callback.answer("Готовый заказ нельзя изменить.", show_alert=True)
            return
        current, next_step = managed_menu_steps.transition(getattr(menu, "managed_menu_step", None))
        if current and current != "appearance":
            await callback.answer("Используйте кнопки текущего шага.", show_alert=True)
            return
        if callback_data.action == "choose_treatment":
            await callback.answer()
            await _show_treatment(callback.message, menu)
            return
        if callback_data.category not in TREATMENTS:
            await callback.answer("Неизвестное оформление.", show_alert=True)
            return
        try:
            changes = {"managed_menu_step": next_step} if current else {}
            await repo.set_premium_preferences(menu.id, visual_style=callback_data.category, **changes)
        except ValueError:
            await callback.answer("Готовый заказ нельзя изменить.", show_alert=True)
            return
        menu = await repo.get(menu.id, full=True)
    await callback.answer()
    if next_step == "mood_final":
        await _show_menu_mood(callback.message, menu.id, language=str(menu.customer.language))
        return
    await callback.message.answer(
        format_premium_dashboard(menu), reply_markup=build_dashboard_kb(menu), parse_mode="HTML",
    )


@router.callback_query(LegacyMenuSetupAction.filter(F.action.in_(["meal", "style"])))
async def upgrade_legacy_menu_setup(
        callback: CallbackQuery,
        state: FSMContext,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Route old wizard buttons to the current meal selector."""
    async with session_factory() as session:
        customer = await current_customer(session, callback.from_user.id)
    if customer is None:
        await callback.answer("Сначала выполните /start", show_alert=True)
        return
    language = getattr(customer.language, "value", customer.language) or "ru"
    await begin_menu_setup(callback.message, state, customer, str(language))
    await callback.answer("Выберите тип меню")


def _next_missing_photo(menu: Menu) -> str | None:
    roles = ("spread", "cover") if getattr(menu, "managed_photo_first", None) == "spread" else ("cover", "spread")
    return next((role for role in roles if not getattr(menu, f"{role}_photo_path", None)), None)


def _photo_step_blocked(menu: Menu, role: str) -> bool:
    first = getattr(menu, "managed_photo_first", None)
    return first is not None and role != first and not getattr(menu, f"{first}_photo_path", None)


def format_premium_dashboard(menu: Menu) -> str:
    """Compact order card with an explicit next step and truthful completion state."""
    language = getattr(getattr(menu, "customer", None), "language", "ru")
    language = getattr(language, "value", language) or "ru"
    count = sum(item.title != "—" for item in menu.items)
    if menu.status == MenuStatus.COMPLETED and getattr(menu, "is_paid", False):
        return completed_order_text(menu.id, count, language)
    if theme := kids_theme(menu):
        title = kids_text(language, THEMES[theme][0])
        name = getattr(menu, "kids_display_name", None)
        statuses = {
            MenuStatus.QUEUED: ("Збираємо меню", "Собираем меню", "Building your menu"),
            MenuStatus.IMAGES_READY: ("Фото страв готові", "Фото блюд готовы", "Dish images ready"),
            MenuStatus.WAITING_FOR_PAYMENT: ("Очікує оплати", "Ожидает оплаты", "Awaiting payment"),
            MenuStatus.PAID: ("Оплату підтверджено", "Оплата подтверждена", "Payment confirmed"),
            MenuStatus.COMPLETED: ("Меню готове", "Меню готово", "Menu ready"),
            MenuStatus.FAILED: ("Не вдалося зібрати", "Не удалось собрать", "Could not finish"),
            MenuStatus.PARTIAL_SUCCESS: ("Комплект готовий частково", "Комплект создан частично", "Partially complete"),
        }
        draft = (
            ("Додайте страви й напої", "Добавьте блюда и напитки", "Add dishes and drinks") if not count
            else ("Перевірте замовлення", "Проверьте заказ", "Review order")
        )
        return "\n".join(filter(None, (
            f"🚀 {title} · #{menu.id}",
            f"{kids_text(language, ('Ім’я', 'Имя', 'Name'))}: {name}" if name else "",
            f"{kids_text(language, ('Страв і напоїв', 'Блюд и напитков', 'Dishes and drinks'))}: {count}",
            kids_text(language, statuses.get(menu.status, draft)),
        )))
    cover = bool(menu.cover_photo_path)
    spread = bool(menu.spread_photo_path)
    complete = int(count > 0) + int(cover) + int(spread)
    progress = "●" * complete + "○" * (3 - complete)
    statuses = {
        MenuStatus.COMPLETED: ("Меню створено. Файли доступні в замовленні.", "Меню создано. Файлы доступны в заказе.", "Menu created. Your files are in the order."),
        MenuStatus.PARTIAL_SUCCESS: ("Частина файлів готова.", "Часть файлов готова.", "Some files are ready."),
        MenuStatus.QUEUED: ("Меню в черзі. Не запускайте повторно.", "Меню поставлено в очередь. Не запускайте повторно.", "Your menu is queued. No need to start again."),
        MenuStatus.IMAGES_READY: ("Ілюстрації готові. Збираємо меню.", "Иллюстрации готовы. Собираем меню.", "Images are ready. We’re assembling your menu."),
        MenuStatus.WAITING_FOR_PAYMENT: ("Перегляд готовий. Перейдіть до оплати.", "Предпросмотр готов. Перейдите к оплате.", "Preview ready. Continue to payment."),
        MenuStatus.PAID: ("Оплату підтверджено. Збираємо файли.", "Оплата подтверждена. Собираем файлы.", "Payment confirmed. We’re preparing your files."),
        MenuStatus.SENT_TO_PRINTSHOP: ("Замовлення передано до друкарні.", "Заказ передан в типографию.", "Order sent to the print shop."),
    }
    if menu.status in statuses:
        next_step = statuses[menu.status]
    elif not count and getattr(menu, "managed_dish_entry", None) == "cuisine":
        next_step = ("Оберіть кухню або введіть свої страви.", "Выберите кухню или введите свои блюда.",
                     "Choose a cuisine or enter your own dishes.")
    elif not count:
        next_step = ("Напишіть страви, кожну з нового рядка.", "Напишите блюда, каждое с новой строки.", "List your dishes, one per line.")
    elif _next_missing_photo(menu) == "cover":
        next_step = ("Додайте фото для обкладинки.", "Добавьте фото для обложки.", "Add a cover photo.")
    elif _next_missing_photo(menu) == "spread":
        next_step = ("Додайте друге фото, для розвороту.", "Добавьте второе фото, для разворота.", "Add a second photo for the inside spread.")
    elif menu.status == MenuStatus.FAILED:
        next_step = ("Не вдалося зібрати меню. Перевірте замовлення.", "Создание не удалось. Проверьте заказ.", "We couldn’t finish the menu. Review your order.")
    else:
        next_step = ("Перевірте замовлення перед створенням.", "Проверьте заказ перед созданием.", "Review your order before creating it.")
    return "\n".join([
        f"🍽 <b>{escape_title(meal_label(menu.meal_period, language))} · #{menu.id}</b>",
        "",
        f"<b>{text_for(language, 'Готовність', 'Готовность', 'Ready')}: {complete}/3</b> · {progress}",
        f"{'✓' if count else '○'} {text_for(language, 'Страви', 'Блюда', 'Dishes')} · {count}",
        f"{'✓' if cover else '○'} {text_for(language, 'Фото обкладинки', 'Фото обложки', 'Cover photo')}",
        f"{'✓' if spread else '○'} {text_for(language, 'Фото розвороту', 'Фото разворота', 'Inside photo')}",
        "",
        f"<b>{text_for(language, *next_step)}</b>",
    ])


def build_dashboard_kb(menu: Menu) -> InlineKeyboardMarkup:
    """Progressive disclosure: one next action, secondary options in a separate screen."""
    if menu.status == MenuStatus.COMPLETED and getattr(menu, "is_paid", False):
        return completed_order_keyboard(
            menu.id, getattr(getattr(menu, "customer", None), "language", "ru"), kids=bool(kids_theme(menu)),
        )
    builder = InlineKeyboardBuilder()
    language = getattr(getattr(menu, "customer", None), "language", "ru")
    language = getattr(language, "value", language) or "ru"
    count = sum(item.title != "—" for item in menu.items)
    is_kids = bool(kids_theme(menu))
    editable = menu.status in (MenuStatus.DRAFT, MenuStatus.FAILED) and not getattr(menu, "is_paid", False)
    can_generate = _kids_ready(menu)
    if not editable:
        builder.button(text=text_for(language, "🔄 Оновити стан", "🔄 Обновить статус", "🔄 Refresh status"),
                       callback_data=MenuAction(action="view", menu_id=menu.id))
        if getattr(menu, "is_paid", False) and menu.status in (
            MenuStatus.PAID, MenuStatus.PARTIAL_SUCCESS, MenuStatus.FAILED,
        ):
            builder.button(text=text_for(language, "📩 Отримати файли", "📩 Получить готовые файлы", "📩 Get your files"),
                           callback_data=MenuAction(action="resend", menu_id=menu.id))
        builder.button(text=text_for(language, "📦 Мої замовлення", "📦 Мои заказы", "📦 My orders"),
                       callback_data="orders_menus")
        builder.button(text=text_for(language, "🏠 До початку", "🏠 В начало", "🏠 Home"),
                       callback_data="back_to_products")
        builder.adjust(1)
        return builder.as_markup()
    if not count:
        if not is_kids and getattr(menu, "managed_dish_entry", None) == "cuisine" and not getattr(menu, "is_paid", False):
            builder.button(text=text_for(language, "🌍 Обрати кухню", "🌍 Выбрать кухню", "🌍 Choose a cuisine"),
                           callback_data=MenuAction(action="choose_cuisine", menu_id=menu.id))
        builder.button(text=text_for(language, "✍️ Додати страви", "✍️ Написать блюда", "✍️ Add dishes"),
                       callback_data=MenuAction(action="bulk_items", menu_id=menu.id))
    elif not is_kids and _next_missing_photo(menu) == "cover":
        builder.button(text=text_for(language, "📷 Додати фото обкладинки", "📷 Добавить фото обложки", "📷 Add cover photo"),
                       callback_data=MenuAction(action="req_cover", menu_id=menu.id))
    elif not is_kids and _next_missing_photo(menu) == "spread":
        builder.button(text=text_for(language, "📖 Додати фото розвороту", "📖 Добавить фото разворота", "📖 Add inside photo"),
                       callback_data=MenuAction(action="req_spread", menu_id=menu.id))
    elif can_generate and menu.status in (MenuStatus.DRAFT, MenuStatus.FAILED):
        builder.button(
            text=text_for(language, "🔎 Перевірити замовлення", "🔎 Проверить заказ", "🔎 Review order"),
            callback_data=MenuAction(action="review_order", menu_id=menu.id),
        )
    if getattr(menu, "is_paid", False) and menu.status in (
        MenuStatus.PAID, MenuStatus.PARTIAL_SUCCESS, MenuStatus.COMPLETED, MenuStatus.FAILED,
    ):
        builder.button(text=text_for(language, "📩 Отримати файли", "📩 Получить готовые файлы", "📩 Get your files"),
                       callback_data=MenuAction(action="resend", menu_id=menu.id))
    builder.button(text=text_for(language, "⚙️ Змінити замовлення", "⚙️ Изменить заказ", "⚙️ Edit order"),
                   callback_data=MenuAction(action="menu_more", menu_id=menu.id))
    builder.button(text=text_for(language, "ℹ️ Що знадобиться", "ℹ️ Что понадобится", "ℹ️ What you’ll need"),
                   callback_data=MenuAction(action="requirements", menu_id=menu.id))
    builder.button(text=text_for(language, "⬅️ Назад", "⬅️ Назад", "⬅️ Back"), callback_data="prod_food_porn")
    builder.adjust(1)
    return builder.as_markup()


def _review_signature(menu: Menu) -> str:
    """Bind a confirmation to exactly the content the customer reviewed."""
    values = [
        menu.id, menu.meal_period, menu.visual_style, menu.menu_mood, getattr(menu, "kids_display_name", None),
        getattr(menu, "output_format", None), menu_photo_fingerprint(menu),
        [(item.id, item.title, str(item.category), item.position, item.meal_slot)
         for item in sorted(menu.items, key=lambda x: x.id)],
    ]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()[:18]


def _format_name(language: str, value: str | None) -> str:
    return text_for(language, *FORMAT_LABELS.get(value or "a3", FORMAT_LABELS["a3"]))


async def _show_order_format(message: Message, menu: Menu) -> None:
    language = str(menu.customer.language)
    options = [
        [InlineKeyboardButton(text=with_icon(_format_name(language, code), FORMAT_ICONS[code]), callback_data=MenuAction(
            action="set_format", menu_id=menu.id, category=code,
        ).pack())] for code in MENU_FORMATS
    ]
    options.append([InlineKeyboardButton(
        text=text_for(language, "⬅️ До замовлення", "⬅️ К заказу", "⬅️ Back to order"),
        callback_data=MenuAction(action="menu_dashboard", menu_id=menu.id).pack(),
    )])
    await message.answer(text_for(
        language, "Як ви використаєте меню?", "Как будете использовать меню?", "How will you use your menu?",
    ), reply_markup=InlineKeyboardMarkup(inline_keyboard=options))


async def _show_order_review(message: Message, menu: Menu) -> None:
    language = str(menu.customer.language)
    def say(uk: str, ru: str, en: str) -> str:
        return text_for(language, uk, ru, en)

    theme = {
        "light": ("Світла", "Светлая", "Light"),
        "dark": ("Темна", "Тёмная", "Dark"),
        "color": ("Кольорова", "Цветная", "Color"),
    }
    style = {"premium_light": "light", "premium_dark": "dark", "premium_colorful": "color"}.get(
        menu.visual_style, menu.visual_style,
    )
    style_label = say(*theme[style]) if style in theme else say("Стандартна", "Стандартная", "Standard")
    rows = [
        f"<b>{say('Перевірте замовлення', 'Проверьте заказ', 'Review your order')} · #{menu.id}</b>",
        f"{say('Меню', 'Меню', 'Menu')}: {escape_title(meal_label(menu.meal_period, language))}",
        f"{say('Оформлення', 'Оформление', 'Look')}: {style_label}",
        f"{say('Формат файлу', 'Формат файла', 'File format')}: {_format_name(language, getattr(menu, 'output_format', None))}",
        f"{say('Фото обкладинки й розвороту', 'Фото обложки и разворота', 'Cover and spread photos')}: "
        f"{'✓' if menu.cover_photo_path else '○'} / {'✓' if menu.spread_photo_path else '○'}",
    ]
    if theme := kids_theme(menu):
        name = getattr(menu, "kids_display_name", None)
        rows[1:3] = [f"{say('Світ', 'Мир', 'World')}: {kids_text(language, THEMES[theme][0])}"]
        rows[-1] = say("Фото не завантажуються", "Фото не загружаются", "No photos are uploaded")
        if theme in COMIC_WORLD_KEYS:
            rows.append(say("📖 Бонус: персональний комікс із 9 кадрів", "📖 Бонус: персональный комикс из 9 кадров", "📖 Bonus: a personalized nine-panel comic"))
        else:
            rows.append(say("🎮 Бонус: ігрова місія у PDF", "🎮 Бонус: игровая миссия в PDF", "🎮 Bonus: a game mission in the PDF"))
        if name:
            rows.append(f"{say('Ім’я', 'Имя', 'Name')}: {escape_title(name)}")
    groups = ([], [])
    for item in sorted(menu.items, key=lambda item: (item.position, item.id)):
        if item.title == "—":
            continue
        group = int(item.category == ItemCategory.DRINK or (
            item.category == ItemCategory.MAIN and is_cocoa_drink(item.title)
        ))
        title = display_dish_title(item.title)
        groups[group].append("• " + escape_title(title if len(title) <= 160 else title[:159] + "…"))
    sections = [say("Страви", "Блюда", "Dishes"), say("Напої", "Напитки", "Drinks")]
    keyboard = InlineKeyboardBuilder()
    keyboard.button(
        text=say("✅ Підтвердити й створити", "✅ Подтвердить и создать", "✅ Confirm and create"),
        callback_data=MenuAction(action="approve_order", menu_id=menu.id, category=_review_signature(menu)),
    )
    if not menu.is_paid:
        keyboard.button(
            text=say("📄 Змінити формат", "📄 Изменить формат", "📄 Change format"),
            callback_data=MenuAction(action="choose_format", menu_id=menu.id),
        )
        keyboard.button(
            text=say("⚙️ Змінити замовлення", "⚙️ Изменить заказ", "⚙️ Edit order"),
            callback_data=MenuAction(action="menu_more", menu_id=menu.id),
        )
    else:
        keyboard.button(
            text=say("⬅️ До замовлення", "⬅️ К заказу", "⬅️ Back to order"),
            callback_data=MenuAction(action="menu_dashboard", menu_id=menu.id),
        )
    keyboard.adjust(1)
    # Telegram message limits also apply to imported orders with long item lists.
    # Keep each full line available rather than hiding lines from the review.
    pieces = ["\n".join(rows)]
    for title, items in zip(sections, groups, strict=True):
        pieces.append(f"<b>{title}</b>\n" + ("\n".join(items) or "—"))
    message_text = "\n\n".join(pieces)
    if len(message_text) <= 3900:
        await message.answer(message_text, reply_markup=keyboard.as_markup(), parse_mode="HTML")
    else:
        await message.answer(pieces[0], parse_mode="HTML")
        for piece in pieces[1:]:
            lines = piece.splitlines()
            for index in range(0, len(lines), 8):
                await message.answer("\n".join(lines[index:index + 8]), parse_mode="HTML")
        await message.answer(
            say("Усе правильно?", "Всё правильно?", "Does everything look right?"),
            reply_markup=keyboard.as_markup(),
        )


@router.callback_query(MenuAction.filter(F.action.in_({"review_order", "choose_format", "set_format"})))
async def review_or_choose_format(
    callback: CallbackQuery, callback_data: MenuAction, session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if not isinstance(callback.message, Message) or callback.message.chat.type != "private":
        await callback.answer("Откройте личный чат с ботом.", show_alert=True)
        return
    action = callback_data.action
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(callback_data.menu_id, full=True, for_update=True)
        if not _owned_by(menu, callback.from_user.id):
            await callback.answer("Сет не найден.", show_alert=True)
            return
        if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or (
            menu.is_paid and action != "review_order"
        ):
            await callback.answer("Этот заказ уже нельзя изменить.", show_alert=True)
            return
        if action == "set_format":
            if callback_data.category not in MENU_FORMATS:
                await callback.answer("Неизвестный формат.", show_alert=True)
                return
            await repo.set_premium_preferences(menu.id, output_format=callback_data.category)
            menu = await repo.get(menu.id, full=True)
    await callback.answer()
    if not menu.is_paid and (action == "choose_format" or not menu.output_format):
        await _show_order_format(callback.message, menu)
    elif not _kids_ready(menu):
        await callback.message.answer(
            format_premium_dashboard(menu), reply_markup=build_dashboard_kb(menu), parse_mode="HTML",
        )
    else:
        await _show_order_review(callback.message, menu)


@router.callback_query(MenuAction.filter(F.action == "choose_mood"))
async def change_menu_mood(
        callback: CallbackQuery,
        callback_data: MenuAction,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Заказ не найден.", show_alert=True)
        return
    if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid:
        await callback.answer("Готовый заказ нельзя изменить.", show_alert=True)
        return
    await callback.answer()
    await callback.message.answer(
        "🎭 <b>Выберите тематику</b>",
        reply_markup=_menu_mood_keyboard(menu.id), parse_mode="HTML",
    )


@router.callback_query(MenuAction.filter(F.action == "menu_dish_methods"))
async def choose_menu_dish_method(
    callback: CallbackQuery, callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """One decision per screen: select how to add dishes."""
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return
    builder = InlineKeyboardBuilder()
    for label, action in (
        ("✍️ Своим списком", "bulk_items"),
        ("🌍 По кухне мира", "choose_cuisine"),
    ):
        builder.button(text=label, callback_data=MenuAction(action=action, menu_id=menu.id))
    if menu.status in (MenuStatus.DRAFT, MenuStatus.FAILED) and not menu.is_paid and menu_photo_consent_valid(menu):
        builder.button(
            text=menu_consent_copy(menu.customer.language)[3],
            callback_data=MenuAction(action="photo_consent_withdraw", menu_id=menu.id),
        )
    builder.button(text="⬅️ К заказу", callback_data=MenuAction(action="menu_dashboard", menu_id=menu.id))
    builder.adjust(1)
    await callback.answer()
    await callback.message.answer(
        "⚜️ <b>Шаг 1/3 · Ваше меню</b>\n\n"
        "Как удобнее выбрать блюда?\n"
        "<i>Оба способа ведут к одному результату. Выберите любой.</i>",
        reply_markup=builder.as_markup(), parse_mode="HTML",
    )


@router.callback_query(MenuAction.filter(F.action == "menu_more"))
async def show_menu_edit_options(
    callback: CallbackQuery, callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return
    if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid:
        await callback.answer(text_for(menu.customer.language, "Замовлення вже обробляється.",
                                       "Заказ уже обрабатывается.", "Order is already being processed."), show_alert=True)
        return
    builder = InlineKeyboardBuilder()
    if kids_theme(menu):
        if menu.status in (MenuStatus.DRAFT, MenuStatus.FAILED) and not menu.is_paid:
            language = menu.customer.language
            for label, action in (
                (("🍽️ Змінити страви", "🍽️ Изменить блюда", "🍽️ Edit dishes"), "bulk_items"),
                (("🌍 Змінити світ", "🌍 Изменить мир", "🌍 Change world"), "kids_choose_theme"),
                (("✍️ Змінити підпис", "✍️ Изменить имя", "✍️ Change name"), "kids_name"),
                (("📄 Змінити формат", "📄 Изменить формат", "📄 Change format"), "choose_format"),
            ):
                builder.button(text=kids_text(language, label), callback_data=MenuAction(action=action, menu_id=menu.id))
        builder.button(text=kids_text(menu.customer.language, ("⬅️ До замовлення", "⬅️ К заказу", "⬅️ Back to order")),
                       callback_data=MenuAction(action="menu_dashboard", menu_id=menu.id))
        builder.adjust(1)
        await callback.answer()
        await callback.message.answer(kids_text(menu.customer.language, ("Налаштування", "Настройки", "Settings")),
                                      reply_markup=builder.as_markup())
        return
    for label, action in (
        ("✍️ Изменить список блюд", "bulk_items"),
        ("🌍 Выбрать кухню мира", "choose_cuisine"),
        ("📝 По категориям", "pick_category"),
        ("🖼️ Заменить обложку" if menu.cover_photo_path else "🖼️ Добавить обложку", "req_cover"),
        ("📖 Заменить разворот" if menu.spread_photo_path else "📖 Добавить разворот", "req_spread"),
    ):
        if action in {"req_cover", "req_spread"} and _photo_step_blocked(menu, action[4:]):
            continue
        builder.button(text=label, callback_data=MenuAction(action=action, menu_id=menu.id))
    if menu.status in (MenuStatus.DRAFT, MenuStatus.FAILED) and not menu.is_paid:
        builder.button(
            text=text_for(str(menu.customer.language), "📄 Змінити формат файлу", "📄 Изменить формат файла", "📄 Change file format"),
            callback_data=MenuAction(action="choose_format", menu_id=menu.id),
        )
        builder.button(text="🎭 Изменить тематику",
                       callback_data=MenuAction(action="choose_mood", menu_id=menu.id))
        builder.button(
            text=text_for(str(menu.customer.language), "🎨 Змінити оформлення", "🎨 Изменить оформление", "🎨 Change look"),
            callback_data=MenuAction(action="choose_treatment", menu_id=menu.id),
        )
    if (menu.status == MenuStatus.DRAFT and not menu.is_paid
            and not menu.cover_photo_path and not menu.spread_photo_path):
        builder.button(
            text=look_text(menu.customer.language, "✦ Использовать мои образы", "✦ Використати мої образи", "✦ Use my looks"),
            callback_data=MenuAction(action="reuse_looks", menu_id=menu.id),
        )
    builder.button(text="⬅️ К заказу", callback_data=MenuAction(action="menu_dashboard", menu_id=menu.id))
    builder.adjust(1)
    await callback.answer()
    await callback.message.answer(
        "⚙️ <b>Настройки гастрономического сета</b>\nВыберите, что хотите изменить.",
        reply_markup=builder.as_markup(), parse_mode="HTML",
    )


@router.callback_query(MenuAction.filter(F.action == "menu_dashboard"))
async def return_to_menu_dashboard(
    callback: CallbackQuery, callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return
    await callback.answer()
    await callback.message.answer(
        format_premium_dashboard(menu), reply_markup=build_dashboard_kb(menu), parse_mode="HTML",
    )


@router.callback_query(MenuAction.filter(F.action == "repeat_order"))
async def repeat_completed_order(
    callback: CallbackQuery,
    callback_data: MenuAction,
    state: FSMContext,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Start an independent draft only on explicit owner request."""
    if not _is_private(callback):
        await callback.answer("Откройте личный чат.", show_alert=True)
        return
    from app.services.settings_service import product_available

    if not await product_available("menu", callback.from_user.id, getattr(callback.from_user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    async with session_factory() as session:
        try:
            draft = await MenuRepository(session).repeat_completed(callback_data.menu_id, callback.from_user.id)
        except ValueError:
            await callback.answer("Заказ недоступен.", show_alert=True)
            return
        language = draft.customer.language
        draft_id = draft.id
        body = format_premium_dashboard(draft)
        keyboard = build_dashboard_kb(draft)
    await state.clear()
    await state.update_data(menu_id=draft_id, ui_lang=str(language))
    await callback.answer(look_text(language, "Новый черновик создан", "Нову чернетку створено", "New draft created"))
    await callback.message.answer(
        look_text(language, "Блюда и стиль скопированы. Фото и оплата не перенесены.", "Страви й стиль скопійовано. Фото та оплату не перенесено.", "Dishes and style copied. Photos and payment were not transferred.")
    )
    await callback.message.answer(body, reply_markup=keyboard, parse_mode="HTML")


@router.callback_query(MenuAction.filter(F.action.in_({"download_menu", "download_recipes", "shopping_list"})))
async def open_order_material(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Access one saved material in a private chat, never generate or bill."""
    if not _is_private(callback):
        await callback.answer("Откройте личный чат.", show_alert=True)
        return
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id) or not menu.is_paid:
        await callback.answer("Заказ недоступен.", show_alert=True)
        return
    language = menu.customer.language
    try:
        if callback_data.action == "shopping_list":
            details, missing = split_recipe_work(menu.items)
            if missing or not details:
                raise MenuDeliveryUnavailable("Shopping list unavailable")
            lines = aggregate_shopping_list(details)
            if not lines:
                raise MenuDeliveryUnavailable("Shopping list unavailable")
            await callback.answer()
            title = look_text(language, "🛒 Список покупок", "🛒 Список покупок", "🛒 Shopping list")
            # Telegram limits text messages to 4096 characters.
            body = title + "\n" + "\n".join(lines)
            for offset in range(0, len(body), 3500):
                await callback.message.answer(body[offset:offset + 3500], parse_mode=None)
            return
        kind = FileKind.PRINT_PDF if callback_data.action == "download_menu" else FileKind.RECIPE_SHEET
        try:
            document = FSInputFile(paid_menu_document(menu, kind))
        except MenuDeliveryUnavailable:
            if kind != FileKind.PRINT_PDF:
                raise
            document = await _archived_menu_upload(menu, session_factory)
    except MenuDeliveryUnavailable:
        await callback.answer(look_text(language, "Материал недоступен. Повторная оплата не нужна.", "Матеріал недоступний. Повторна оплата не потрібна.", "Material unavailable. No new payment required."), show_alert=True)
        return
    await callback.answer()
    await callback.bot.send_document(
        chat_id=callback.from_user.id, document=document, request_timeout=180,
    )


async def _archived_menu_upload(menu, session_factory):
    try:
        async with session_factory() as session:
            archive = await menu_archive_read.find_pdf(session, menu, get_settings().storage_root)
        if archive:
            return BufferedInputFile(await menu_archive_read.read_pdf(archive), filename=archive.name)
    except (menu_archive.ArchiveUnavailable, SQLAlchemyError):
        pass
    raise MenuDeliveryUnavailable("Archived menu is unavailable")


@router.callback_query(MenuAction.filter(F.action == "resend"))
async def resend_paid_menu(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Resend saved PDFs; never re-enter the AI pipeline or payment flow."""
    if not _is_private(callback):
        await callback.answer("Откройте личный чат.", show_alert=True)
        return
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)

    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Заказ не найден.", show_alert=True)
        return

    try:
        try:
            booklet, recipes = paid_menu_documents(menu)
            booklet_document = FSInputFile(str(booklet))
        except MenuDeliveryUnavailable:
            recipes = paid_menu_document(menu, FileKind.RECIPE_SHEET)
            booklet_document = await _archived_menu_upload(menu, session_factory)
    except MenuDeliveryUnavailable:
        await callback.answer(
            "Готовые файлы недоступны. Обратитесь в поддержку; повторно оплачивать не нужно.",
            show_alert=True,
        )
        return

    await callback.answer("Отправляем сохранённые файлы.")
    try:
        await callback.bot.send_document(
            chat_id=callback.from_user.id,
            document=booklet_document,
            request_timeout=180,
        )
        await callback.bot.send_document(
            chat_id=callback.from_user.id,
            document=FSInputFile(str(recipes)),
            request_timeout=180,
        )
    except Exception:
        logger.exception("Paid menu resend failed for order %s", menu.id)
        await callback.message.answer(
            "Не удалось доставить файлы. Заказ и оплата сохранены; попробуйте позже."
        )
        return

    async with session_factory() as session:
        await MenuRepository(session).set_status(menu.id, MenuStatus.COMPLETED)
    await callback.message.answer("Оба документа повторно отправлены. 💛")


_reprint_slot = asyncio.Semaphore(1)


@router.message(Command("reprint"), F.chat.type == "private")
async def reprint_menu_pdf(
    message: Message,
    command: CommandObject,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Send a fresh PDF copy to its owner without changing the saved order."""
    number = (command.args or "").strip()
    if not number.isascii() or not number.isdecimal() or not 1 <= len(number) <= 9:
        await message.answer("Укажи номер сета, например: /reprint 143")
        return
    if message.from_user is None or message.chat.id != message.from_user.id:
        return

    async with session_factory() as session:
        menu = await MenuRepository(session).get(int(number), full=True)
    if not _owned_by(menu, message.from_user.id) or not menu.is_paid:
        await message.answer("Готовый сет с таким номером не найден.")
        return
    if _reprint_slot.locked():
        await message.answer("Уже собираю PDF. Подожди немного.")
        return

    async with _reprint_slot:
        await message.answer("Собираю свежий PDF из сохранённых фото. Повторной оплаты не будет.")
        try:
            with TemporaryDirectory(prefix="menu-reprint-") as output:
                try:
                    paid_menu_document(menu, FileKind.PRINT_PDF)
                    archived = False
                except MenuDeliveryUnavailable:
                    await _archived_menu_upload(menu, session_factory)
                    archived = True
                pdf = await asyncio.to_thread(
                    reprint_paid_menu, menu, settings, Path(output), archived_pdf_verified=archived,
                )
                await message.bot.send_document(
                    chat_id=message.from_user.id,
                    document=FSInputFile(pdf, filename=f"Меню-{menu.id}-новая-вёрстка.pdf"),
                    caption=f"Сет №{menu.id} · обновлённая вёрстка",
                    request_timeout=180,
                )
        except (MenuPortraitUnavailable, OSError, ValueError):
            logger.exception("Saved assets unavailable for menu reprint %s", menu.id)
            await message.answer(
                "Не удалось пересобрать PDF из сохранённых файлов. Старый PDF и заказ не изменены."
            )
        except Exception:
            logger.exception("Menu reprint delivery failed for %s", menu.id)
            await message.answer("Не удалось отправить обновлённый PDF. Заказ не изменён.")


@router.callback_query(MenuAction.filter(F.action == "requirements"))
async def show_generation_requirements(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Показывает, какие данные ещё нужны для запуска генерации."""
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)

    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return

    if kids_theme(menu):
        await callback.answer(
            "Добавьте блюда и напитки, затем проверьте заказ. Фото не нужны.",
            show_alert=True,
        )
        return
    missing = []
    if not any(item.title != "—" for item in menu.items):
        missing.append("добавьте хотя бы одно блюдо")
    if not menu.cover_photo_path:
        missing.append("загрузите фото обложки")
    if not menu.spread_photo_path:
        missing.append("загрузите фото разворота")

    if missing:
        message = "Чтобы запустить генерацию, " + ", ".join(missing) + "."
    else:
        message = "Всё готово. Можно запускать генерацию."

    await callback.answer(message, show_alert=True)


async def explain_legacy_generation_requirements(callback: CallbackQuery) -> None:
    """Совместимость со старой кнопкой: точный текст для устаревшего сценария."""
    await callback.answer(
        "Добавьте хотя бы одно блюдо и загрузите фото обложки и разворота.",
        show_alert=True,
    )


# Оставляем прежнее имя для интеграций, которые могли импортировать функцию напрямую.
explain_generation_requirements = explain_legacy_generation_requirements


# --- НОВЫЕ ИНТЕРАКТИВНЫЕ ФУНКЦИИ (на уровне модуля) ---

def format_gift_delivery_text(menu: Menu) -> str:
    """Формирует текст подарка для супруга с сокрытием блюд под спойлерами."""
    lines = [
        "⚜️ <b>Ваш персональний Гастрономічний Сет</b> ⚜️",
        "<i>Кохана людина підготувала для вас тиждень вишуканої смакової турботи.</i>\n",
        "<b>Меню страв на цей тиждень:</b>"
    ]

    for idx, item in enumerate(menu.items, start=1):
        lines.append(f"<b>Вечеря {idx}:</b> <tg-spoiler>{item.title}</tg-spoiler>")
        if item.romantic_price:
            lines.append(f"💌 <i>Ціна задоволення: {item.romantic_price}</i>\n")

    lines.append("Натисніть кнопку нижче, коли розпочнете готування, або сповістіть партнера про готовність.")
    return "\n".join(lines)


def get_cooking_webapp_keyboard(menu_id: int, miniapp_url: str) -> InlineKeyboardMarkup:
    """Клавиатура для открытия Mini App (режим Шеф-повара) и отчета о готовности."""
    url = f"{miniapp_url.rstrip('/')}/cook/{menu_id}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👨‍🍳 Відкрити режим Шеф-кухаря", web_app=WebAppInfo(url=url))],
        [InlineKeyboardButton(text="✅ Блюдо подано (Повідомити)", callback_data=f"dish_ready_{menu_id}")]
    ])


@router.callback_query(F.data.startswith("dish_ready_"))
async def notify_partner_about_meal(callback: CallbackQuery) -> None:
    """Хендер уведомления дарящего о том, что ужин готов."""
    menu_id = int(callback.data.removeprefix("dish_ready_"))

    async with async_session_maker() as session:
        menu = await session.get(Menu, menu_id)
        if not menu:
            await callback.answer("Меню не знайдено.", show_alert=True)
            return

        customer = await session.get(Customer, menu.customer_id)
        if not customer:
            await callback.answer("Дані про замовника відсутні.", show_alert=True)
            return

        giver_telegram_id = customer.telegram_user_id

    try:
        await callback.bot.send_message(
            chat_id=giver_telegram_id,
            text=(
                "🥂 <b>Ваш шеф-повар повідомляє, що вечеря готова!</b>\n\n"
                "Саме час сідати за стіл і насолоджуватися моментом. "
                "Не забудьте сплатити романтичну «вартість» цього шедевра! 💛"
            ),
            parse_mode="HTML"
        )
    except Exception:
        pass

    await callback.answer("🎉 Повідомлення успішно надіслано вашому партнеру!", show_alert=True)


# --- ПОШАГОВЫЙ МАСТЕР МЕНЮ ---


def _owned_by(menu: Menu | None, telegram_user_id: int) -> bool:
    return bool(
        menu
        and getattr(menu, "customer", None)
        and menu.customer.telegram_user_id == telegram_user_id
    )


def _private_history_hint(language: str | None) -> str:
    return {
        "uk": "Відкрийте історію замовлень в особистому чаті з ботом.",
        "en": "Open your order history in a private chat with the bot.",
    }.get((language or "").lower().split("-", 1)[0], "Откройте историю заказов в личном чате с ботом.")


@router.callback_query(MenuAction.filter(F.action == "view"))
async def view_dashboard(
        callback: CallbackQuery,
        callback_data: MenuAction,
        state: FSMContext,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if not isinstance(callback.message, Message) or callback.message.chat.type != "private":
        await callback.answer(_private_history_hint(callback.from_user.language_code), show_alert=True)
        return
    await state.set_state(None)
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)

    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return

    await callback.message.edit_text(
        format_premium_dashboard(menu),
        reply_markup=build_dashboard_kb(menu),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(MenuAction.filter(F.action == "pick_category"))
async def pick_item_category(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Open a real category picker for the full-day menu."""
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return
    if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED):
        await callback.answer("Готовый заказ нельзя изменять.", show_alert=True)
        return
    language = getattr(menu.customer.language, "value", menu.customer.language) or "ru"
    labels = {
        "ru": ("Основные блюда", "Салаты", "Напитки", "Супы", "Закуски", "Десерты"),
        "uk": ("Основні страви", "Салати", "Напої", "Супи", "Закуски", "Десерти"),
        "en": ("Main dishes", "Salads", "Drinks", "Soups", "Appetizers", "Desserts"),
    }
    categories = (
        ItemCategory.MAIN, ItemCategory.SALAD, ItemCategory.DRINK,
        ItemCategory.SOUP, ItemCategory.APPETIZER, ItemCategory.DESSERT,
    )
    builder = InlineKeyboardBuilder()
    for category, label in zip(categories, labels.get(str(language), labels["ru"]), strict=True):
        builder.button(
            text=with_icon(label, DISH_ICONS[category.value]),
            callback_data=MenuAction(
                action="edit_category", menu_id=menu.id, category=category.value,
            ),
        )
    builder.button(
        text="⬅️ Назад",
        callback_data=MenuAction(action="menu_dish_methods", menu_id=menu.id),
    )
    builder.adjust(2, 2, 2, 1)
    await callback.message.edit_text(
        text_for(
            str(language),
            "🍽️ <b>Оберіть категорію страв</b>\nДодавайте страви по одній категорії.",
            "🍽️ <b>Выберите категорию блюд</b>\nДобавляйте блюда по одной категории.",
            "🍽️ <b>Choose a dish category</b>\nAdd dishes one category at a time.",
        ),
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(MenuAction.filter(F.action == "choose_cuisine"))
async def choose_cuisine(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return
    if kids_theme(menu):
        await callback.answer(kids_content_message(menu.customer.language), show_alert=True)
        return
    if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED):
        await callback.answer("Готовый заказ нельзя изменять.", show_alert=True)
        return
    language = getattr(menu.customer.language, "value", menu.customer.language) or "ru"
    builder = InlineKeyboardBuilder()
    for cuisine in CUISINES:
        builder.button(
            text=cuisine.label(str(language)),
            callback_data=MenuAction(
                action="cuisine", menu_id=menu.id, category=cuisine.code,
            ),
        )
    builder.button(text="⬅️ Назад", callback_data=MenuAction(action="view", menu_id=menu.id))
    builder.adjust(2, 2, 2, 2, 1)
    await callback.message.edit_text(
        text_for(
            str(language),
            "🌍 <b>Оберіть кухню світу</b>\n"
            "Я запропоную цілісне меню із закускою, основною стравою, "
            "напоєм і десертом. Список можна змінити перед генерацією.",
            "🌍 <b>Выберите кухню мира</b>\n"
            "Я предложу цельный набор с закуской, основным блюдом, "
            "напитком и десертом. Список можно изменить до генерации.",
            "🌍 <b>Choose a cuisine</b>\n"
            "I'll suggest a cohesive menu with starter, main course, "
            "drink and dessert. You can edit it before generation.",
        ),
        parse_mode="HTML",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(MenuAction.filter(F.action == "cuisine"))
async def apply_cuisine(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(callback_data.menu_id, full=True)
        if not _owned_by(menu, callback.from_user.id):
            await callback.answer("Сет не найден.", show_alert=True)
            return
        if kids_theme(menu):
            await callback.answer(kids_content_message(menu.customer.language), show_alert=True)
            return
        if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED):
            await callback.answer("Готовый заказ нельзя изменять.", show_alert=True)
            return
        language = getattr(menu.customer.language, "value", menu.customer.language) or "ru"
        try:
            entries = cuisine_menu(callback_data.category or "", str(language))
        except ValueError:
            await callback.answer("Кухня не найдена.", show_alert=True)
            return
        # replace_menu_plan expires ORM instances; menu.id must not be accessed
        # afterwards because async SQLAlchemy cannot lazy-refresh it here.
        stable_menu_id = callback_data.menu_id
        await repo.replace_menu_plan(
            menu_id=stable_menu_id,
            entries=[(entry.meal_slot, entry.title, entry.category) for entry in entries],
        )
        menu = await repo.get(stable_menu_id, full=True)
    if getattr(menu, "managed_dish_entry", None) == "cuisine":
        await callback.message.edit_text(
            format_premium_dashboard(menu), reply_markup=build_dashboard_kb(menu), parse_mode="HTML",
        )
        await callback.answer(text_for(language, "Добірку додано", "Подборка добавлена", "Selection added"))
        return
    selection_title = text_for(language, "Страви в добірці", "Блюда в подборке", "Selected dishes")
    selection = "\n".join("• " + escape_title(entry.title) for entry in entries)
    hint = text_for(
        language,
        "Страви можна змінити перед створенням меню.",
        "Блюда можно изменить перед созданием меню.",
        "You can change the dishes before creating your menu.",
    )
    await callback.message.edit_text(
        f"{format_premium_dashboard(menu)}\n\n<b>{selection_title}</b>\n{selection}\n\n<i>{hint}</i>",
        reply_markup=build_dashboard_kb(menu), parse_mode="HTML",
    )
    await callback.answer(text_for(language, "Добірку додано", "Подборка добавлена", "Selection added"))


@router.callback_query(MenuAction.filter(F.action.in_(["edit_plan", "edit_category", "bulk_items"])))
async def prompt_menu_plan(
        callback: CallbackQuery,
        callback_data: MenuAction,
        state: FSMContext,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return
    if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid:
        await callback.answer("Готовый заказ нельзя изменять.", show_alert=True)
        return
    language = getattr(menu.customer.language, "value", menu.customer.language)
    await state.set_state(PremiumMenuStates.waiting_for_dish_list)
    await state.update_data(
        menu_id=callback_data.menu_id,
        ui_lang=language,
        selected_category=(callback_data.category if callback_data.action == "edit_category" else None),
    )
    if kids_theme(menu) and callback_data.action != "edit_category":
        await callback.message.edit_text(
            kids_input_example(language),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=text_for(language, "⬅️ До замовлення", "⬅️ К заказу", "⬅️ Back to order"),
                                      callback_data=MenuAction(action="view", menu_id=menu.id).pack())],
            ]),
            parse_mode="HTML",
        )
        await callback.answer()
        return
    await callback.message.edit_text(
        (text_for(
            language,
            "✍️ <b>Введіть страви вибраної категорії</b>\nКожна страва з нового рядка. Інші категорії збережуться.",
            "✍️ <b>Введите блюда выбранной категории</b>\nКаждое блюдо с новой строки. Другие категории сохранятся.",
            "✍️ <b>Enter dishes for this category</b>\nOne dish per line. Other categories are preserved.",
        ) if callback_data.action == "edit_category" else text_for(
            language,
            "🖋 <b>Введіть усе меню одним повідомленням</b>\n\n"
            "Заголовки <b>Сніданок, Обід, Вечеря</b> не вважаються стравами. "
            "Кожен інший рядок — окрема страва. Маркери, тире та нумерація дозволені.\n\n"
            "Можна змішувати мови, використовувати трансліт і допускати невеликі помилки.\n\n"
            "<pre>Сніданок\n- Омлет\nКава\n\nОбід:\n1. Борщ\nСалат Цезар\n\nВечеря\nСтейк\nЧервоне вино</pre>",
            "🖋 <b>Введите всё меню одним сообщением</b>\n\n"
            "Заголовки <b>Завтрак, Обед, Ужин</b> не считаются блюдами. "
            "Каждая другая строка — отдельное блюдо. Маркеры, тире и нумерация допустимы.\n\n"
            "Можно смешивать языки, использовать транслит и допускать небольшие опечатки.\n\n"
            "<pre>Завтрак\n- Омлет\nКофе\n\nОбед:\n1. Борщ\nСалат Цезарь\n\nУжин\nСтейк\nКрасное вино</pre>",
            "🖋 <b>Send the entire menu in one message</b>\n\n"
            "The headings <b>Breakfast, Lunch, Dinner</b> are separators, not dishes. "
            "Every other line is one dish. Bullets, dashes, and numbering are allowed.\n\n"
            "Languages may be mixed; transliteration and minor typos are accepted.\n\n"
            "<pre>Breakfast\n- Omelet\nCoffee\n\nLunch:\n1. Soup\nCaesar salad\n\nDinner\nSteak\nRed wine</pre>",
        )),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data=MenuAction(action="view", menu_id=menu.id).pack())],
            [InlineKeyboardButton(text="🏠 В начало", callback_data="back_to_products")],
        ]),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(PremiumMenuStates.waiting_for_dish_list, F.text)
async def receive_dish_list(
        message: Message,
        state: FSMContext,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    data = await state.get_data()
    menu_id = data.get("menu_id")
    language = data.get("ui_lang", "ru")
    selected_category = data.get("selected_category")
    try:
        entries = parse_menu_plan(message.text, language=language)
    except (ValueError, TypeError) as exc:
        await message.answer(
            text_for(
                language,
                f"⚠️ Не вдалося розпізнати меню: {exc}.\nДодайте від 1 до 18 страв — кожну з нового рядка.",
                f"⚠️ Не удалось распознать меню: {exc}.\nДобавьте от 1 до 18 блюд — каждое с новой строки.",
                f"⚠️ Could not parse the menu: {exc}.\nAdd 1 to 18 dishes, one per line.",
            )
        )
        return
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(menu_id, full=True, for_update=True)
        if not _owned_by(menu, message.from_user.id):
            await state.clear()
            await message.answer("Сет не найден. Вернитесь в /start.")
            return
        if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid:
            await state.clear()
            await message.answer(text_for(
                language, "Це замовлення вже не можна змінити.", "Этот заказ уже нельзя изменить.",
                "This order can no longer be edited.",
            ))
            return
        if kids_theme(menu):
            try:
                for entry in entries:
                    validate_kids_item(entry.title, selected_category or entry.category)
            except KidsMenuContentError:
                await message.answer(kids_content_message(language))
                return
        if selected_category:
            try:
                category = ItemCategory(selected_category)
            except ValueError:
                await message.answer("Категория устарела. Выберите её заново.")
                return
            await repo.replace_category_items(
                menu_id=menu_id, category=category,
                titles=[entry.title for entry in entries],
            )
        else:
            await repo.replace_menu_plan(
                menu_id=menu_id,
                entries=[(entry.meal_slot, entry.title, entry.category) for entry in entries],
            )
        menu = await repo.get(menu_id, full=True)
    await state.set_state(None)
    await message.answer(
        format_premium_dashboard(menu),
        reply_markup=build_dashboard_kb(menu),
        parse_mode="HTML",
    )


@router.callback_query(MenuAction.filter(F.action.in_(["req_cover", "req_spread"])))
async def prompt_photo(
        callback: CallbackQuery,
        callback_data: MenuAction,
        state: FSMContext,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True)
    if not _owned_by(menu, callback.from_user.id):
        await callback.answer("Сет не найден.", show_alert=True)
        return
    if kids_theme(menu):
        await callback.answer("Для детского меню загрузка фото отключена.", show_alert=True)
        return
    is_cover = callback_data.action == "req_cover"
    if _photo_step_blocked(menu, "cover" if is_cover else "spread"):
        first = _next_missing_photo(menu)
        language = getattr(menu.customer.language, "value", menu.customer.language)
        await callback.answer(text_for(
            language, "Спочатку додайте фото обкладинки.", "Сначала добавьте фото обложки.", "Add the cover photo first.",
        ) if first == "cover" else text_for(
            language, "Спочатку додайте фото розвороту.", "Сначала добавьте фото разворота.", "Add the inside photo first.",
        ), show_alert=True)
        return
    target_state = PremiumMenuStates.waiting_for_cover if is_cover else PremiumMenuStates.waiting_for_spread
    role_name = "обложки" if is_cover else "разворота"

    await state.set_state(target_state)
    await state.update_data(menu_id=callback_data.menu_id)

    await callback.message.edit_text(
        f"🖼 <b>Отправьте фотографию для {role_name}</b>\n\n"
        "Лицо должно быть хорошо видно, без сильных фильтров. "
        "Лучше использовать вертикальный кадр, снятый не сверху.\n\n"
        "<i>Отправьте именно фото, а не документ.</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data=MenuAction(action="view", menu_id=menu.id).pack())],
            [InlineKeyboardButton(text="🏠 В начало", callback_data="back_to_products")],
        ]),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(PremiumMenuStates.waiting_for_cover, F.photo)
@router.message(PremiumMenuStates.waiting_for_spread, F.photo)
async def receive_photo(
        message: Message,
        state: FSMContext,
        bot: Bot,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    data = await state.get_data()
    menu_id = data.get("menu_id")
    current_state = await state.get_state()
    role = "cover" if current_state == PremiumMenuStates.waiting_for_cover.state else "spread"

    role_label = "обложки" if role == "cover" else "разворота"
    # Send feedback before either the Neon query or Telegram download.
    await _photo_status_notice(
        message,
        f"📥 Фото для {role_label} получено. "
        "Проверяю заказ и загружаю файл…",
    )
    try:
        async with session_factory() as session:
            existing = await MenuRepository(session).get(menu_id, full=True)
    except SQLAlchemyError:
        logger.exception("Menu photo ownership lookup failed for menu %s", menu_id)
        await _photo_status_notice(
            message, "⚠️ База данных временно недоступна. "
            "Фото ещё не сохранено, повторите отправку позже.",
        )
        return
    if not _owned_by(existing, message.from_user.id):
        await state.clear()
        await message.answer("Сет не найден. Вернитесь в /start.")
        return
    if kids_theme(existing):
        await state.clear()
        await message.answer("Для детского меню фото не принимаются.")
        return
    if _photo_step_blocked(existing, role):
        await state.set_state(None)
        await message.answer(
            format_premium_dashboard(existing), reply_markup=build_dashboard_kb(existing), parse_mode="HTML",
        )
        return

    try:
        path = await StorageService(settings).save_telegram_photo(
            bot, message.photo[-1].file_id, menu_id=menu_id, role=role
        )
    except InvalidImageError:
        await message.answer(
            f"⚠️ Ошибка формата. Загрузите корректное фото (до {settings.max_upload_mb} MB)."
        )
        return
    except PhotoTransferUnavailable:
        logger.warning(
            "Menu photo cannot be downloaded from Telegram: menu=%s role=%s",
            menu_id, role,
        )
        await message.answer(
            f"⚠️ Telegram не передал фото для {role_label}. "
            "Сет сохранён, повторите отправку этого фото. "
            "Повторно создавать заказ не нужно."
        )
        return

    try:
        async with session_factory() as session:
            repo = MenuRepository(session)
            kwargs = (
                {"cover": str(path), "cover_file_id": message.photo[-1].file_id}
                if role == "cover"
                else {"spread": str(path), "spread_file_id": message.photo[-1].file_id}
            )
            await repo.set_photos(menu_id, **kwargs)
            menu = await repo.get(menu_id, full=True)
    except ValueError:
        await state.set_state(None)
        await _photo_status_notice(message, "Сет уже в обработке. Фото не заменены.")
        return
    except SQLAlchemyError:
        logger.exception("Menu photo DB persistence failed for menu %s", menu_id)
        await _photo_status_notice(
            message, "⚠️ Фото получено, но база данных сейчас недоступна. "
            "Попробуйте повторить отправку позже; новый заказ не нужен.",
        )
        return

    await state.set_state(None)
    await _photo_status_notice(
        message, f"✅ Фото для {role_label} сохранено. Обновляю карточку сета."
    )
    msg = await message.answer(
        format_premium_dashboard(menu),
        reply_markup=build_dashboard_kb(menu),
        parse_mode="HTML"
    )
    await state.update_data(dashboard_message_id=msg.message_id)


@router.message(PremiumMenuStates.waiting_for_cover, ~F.text.startswith("/"))
@router.message(PremiumMenuStates.waiting_for_spread, ~F.text.startswith("/"))
async def photo_invalid_format(message: Message, settings: Settings) -> None:
    await message.answer(f"⚠️ Пожалуйста, отправьте сжатое фото (до {settings.max_upload_mb} MB).")


@router.callback_query(MenuAction.filter(F.action.in_({"photo_consent_no", "photo_consent_withdraw"})))
async def stop_menu_photo_consent(
    callback: CallbackQuery, callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        menu = await MenuRepository(session).get(callback_data.menu_id, full=True, for_update=True)
        if not _owned_by(menu, callback.from_user.id):
            await callback.answer("Сет не найден.", show_alert=True)
            return
        if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid:
            await callback.answer("Этот заказ уже в обработке или завершён.", show_alert=True)
            return
        _, _, later, _, withdrawn, _ = menu_consent_copy(menu.customer.language)
        if callback_data.action == "photo_consent_withdraw":
            menu.portrait_ai_consent = None
            await session.commit()
            await callback.answer(withdrawn, show_alert=True)
        else:
            await callback.answer(later)


@router.callback_query(MenuAction.filter(F.action.in_({"generate", "approve_order", "photo_consent_yes"})))
async def confirm_generation(
        callback: CallbackQuery, callback_data: MenuAction,
        state: FSMContext, session_factory: async_sessionmaker[AsyncSession],
        pipeline: MenuPipeline,
) -> None:
    if isinstance(callback, CallbackQuery) and (
        not isinstance(callback.message, Message) or callback.message.chat.type != "private"
    ):
        await callback.answer("Откройте личный чат с ботом.", show_alert=True)
        return
    async with session_factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(callback_data.menu_id, full=True, for_update=True)

        if not _owned_by(menu, callback.from_user.id):
            await callback.answer("Сет не найден.", show_alert=True)
            return
        if menu.status == MenuStatus.COMPLETED:
            await callback.answer("Сет уже успешно завершен.", show_alert=True)
            return
        if kids_theme(menu):
            try:
                validate_kids_items(menu.items)
            except KidsMenuContentError:
                await callback.answer(kids_content_message(menu.customer.language), show_alert=True)
                return
        blocked_role = rejected_portrait_role(menu)
        if blocked_role:
            note, label = rejected_portrait_copy(menu.customer.language, blocked_role)
            await callback.answer()
            await callback.message.answer(
                note, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                    text=label, callback_data=MenuAction(action=f"req_{blocked_role}", menu_id=menu.id).pack(),
                )]]),
            )
            return
        if getattr(menu, "visual_style", None) in TREATMENTS:
            try:
                require_menu_scene(pipeline.settings, menu)
            except MenuPortraitUnavailable:
                await callback.answer(portrait_waiting_text(menu.customer.language), show_alert=True)
                return
        if menu.status == MenuStatus.QUEUED:
            if callback_data.action != "generate":
                await callback.answer("Сет уже формируется.", show_alert=True)
                return
            if getattr(menu, "visual_style", None) in TREATMENTS and not menu_photo_consent_valid(menu):
                await callback.answer(portrait_waiting_text(menu.customer.language), show_alert=True)
                return
            # A crashed worker can leave QUEUED forever. Lease state, not
            # QUEUED alone, determines whether another worker is active.
            active = await session.scalar(
                select(Menu.id).where(
                    Menu.id == menu.id,
                    Menu.processing_token.is_not(None),
                    Menu.processing_lease_until > func.now(),
                )
            )
            if active is not None:
                await callback.answer("Сет уже формируется.", show_alert=True)
                return
            await pipeline.submit(menu.id, callback.from_user.id)
            await callback.answer("Повторно запускаю обработку этого же сета.")
            return
        if not _kids_ready(menu):
            await callback.answer(
                "Добавьте блюда; персональные фото в детском меню не принимаются."
                if kids_theme(menu) else "Добавьте блюда и загрузите два фото.",
                show_alert=True,
            )
            return

        if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED):
            await callback.answer("Этот заказ уже в обработке.", show_alert=True)
            return
        if callback_data.action == "approve_order" and (
            callback_data.category != _review_signature(menu)
            or (not menu.is_paid and not getattr(menu, "output_format", None))
        ):
            await callback.answer("Заказ изменился. Проверьте его ещё раз.", show_alert=True)
            return
        if callback_data.action == "generate":
            # Old buttons still recover queued jobs above. Editable orders must
            # pass through the same review screen as new buttons.
            await callback.answer()
            if not menu.is_paid and not getattr(menu, "output_format", None):
                await _show_order_format(callback.message, menu)
            else:
                await _show_order_review(callback.message, menu)
            return
        if getattr(menu, "visual_style", None) in TREATMENTS and not menu_photo_consent_valid(menu):
            plain, allow, later, _, _, stale = menu_consent_copy(menu.customer.language)
            fingerprint = menu_photo_fingerprint(menu)
            if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid or not fingerprint:
                await callback.answer(stale, show_alert=True)
                return
            if callback_data.action == "photo_consent_yes":
                if callback_data.category != _review_signature(menu):
                    await callback.answer(stale, show_alert=True)
                    return
                try:
                    accept_menu_photo_consent(menu, fingerprint[:24])
                except ValueError:
                    await callback.answer(stale, show_alert=True)
                    return
            else:
                keyboard = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text=allow, callback_data=MenuAction(
                        action="photo_consent_yes", menu_id=menu.id, category=_review_signature(menu),
                    ).pack())],
                    [InlineKeyboardButton(text=later, callback_data=MenuAction(
                        action="photo_consent_no", menu_id=menu.id,
                    ).pack())],
                ])
                await callback.answer()
                await callback.message.answer(plain, reply_markup=keyboard)
                return
        elif callback_data.action == "photo_consent_yes":
            await callback.answer("Этот запрос уже обработан.", show_alert=True)
            return

        if menu.status == MenuStatus.DRAFT and not menu.is_paid and isinstance(session, AsyncSession):
            await attribute_approved_menu(
                session, menu_id=menu.id, telegram_id=callback.from_user.id,
                product="kids_menu" if kids_theme(menu) else "menu", settings=get_settings(),
            )
        await repo.set_status(menu.id, MenuStatus.QUEUED)

    await pipeline.submit(menu.id, callback.from_user.id, pending_only=True)
    await state.clear()
    await callback.answer("Отправлено в обработку")
    await callback.message.edit_text(
        f"⚜️️ <b>Гастрономический сет #{menu.id}</b>\n"
        f"Статус: 🟡 <i>Утвержден, отправлен в нейросети</i>\n\n"
        f"<i>Алгоритмы генерируют рецепты и консолидируют лист закупок.\nОжидайте готовый PDF-документ.</i>",
        parse_mode="HTML"
    )


async def send_history(
        message: Message,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        telegram_user_id: int | None = None,
) -> None:
    # Keep the guard here as well so future callers cannot publish an archive.
    if message.chat.type != "private":
        language = message.from_user.language_code if message.from_user else None
        await message.answer(_private_history_hint(language))
        return
    if telegram_user_id is None:
        if message.from_user is None:
            return
        telegram_user_id = message.from_user.id
    if message.chat.id != telegram_user_id:
        return
    async with session_factory() as session:
        customer = await current_customer(session, telegram_user_id)
        menus = await MenuRepository(session).recent_for_customer(customer.id, limit=10) if customer else []

    if not menus:
        await message.answer(
            "📚 <b>Ваш архив пуст.</b>\n<i>Создайте первый сет через главное меню.</i>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🍽 Создать меню", callback_data="prod_food_porn")],
                [InlineKeyboardButton(text="⬅️ Мои заказы / My orders", callback_data="home_orders")],
            ]),
            parse_mode="HTML",
        )
        return

    builder = InlineKeyboardBuilder()
    for m in menus:
        status_emoji = "🟢" if m.status == MenuStatus.COMPLETED else "🔴" if m.status == MenuStatus.FAILED else "🟡"
        btn_text = f"{status_emoji} Сет #{m.id} ({m.created_at:%d.%m})"
        builder.button(text=btn_text, callback_data=MenuAction(action="view", menu_id=m.id))

    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="♡ Избранное / Favorites", callback_data="studio:favorites:list"))
    builder.row(InlineKeyboardButton(text="✦ Мои образы / My looks", callback_data="studio:looks:list"))
    builder.row(InlineKeyboardButton(text="♡ Мои рецепты / My recipes", callback_data="studio:recipes:list"))
    builder.row(InlineKeyboardButton(text="⬅️ Мои заказы / My orders", callback_data="home_orders"))

    await message.answer(
        "📚 <b>Архив ваших гастрономических сетов:</b>\n<i>Выберите сет для просмотра или управления:</i>",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )


@router.message(Command("history"))
async def history_command(
        message: Message,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await send_history(message, session_factory)


@router.callback_query(MenuAction.filter(F.action.in_({"reuse_looks", "reuse_confirm"})))
async def reuse_saved_looks(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if not _is_private(callback):
        await callback.answer("Откройте личный чат.", show_alert=True)
        return
    try:
        async with session_factory() as session:
            studio = MenuStudio(session)
            customer = await studio.owner(callback.from_user.id)
            language = customer.language
            draft = await MenuRepository(session).get(callback_data.menu_id, full=True)
            if (not _owned_by(draft, callback.from_user.id) or draft.status != MenuStatus.DRAFT
                    or draft.is_paid or kids_theme(draft) or draft.cover_photo_path or draft.spread_photo_path):
                raise ValueError("Draft unavailable")
            if callback_data.action == "reuse_confirm":
                await studio.reuse_looks(customer, int(callback_data.category or "0"), draft.id)
                draft = await MenuRepository(session).get(callback_data.menu_id, full=True)
                body = format_premium_dashboard(draft)
                keyboard = build_dashboard_kb(draft)
            else:
                _, _, ids = await studio.entries(customer, "looks")
                builder = InlineKeyboardBuilder()
                for source_id in ids[:20]:
                    try:
                        if len(await studio.portraits(customer, source_id)) != 2:
                            continue
                    except ValueError:
                        continue
                    builder.row(InlineKeyboardButton(
                        text=f"✓ #{source_id}", callback_data=MenuAction(
                            action="reuse_confirm", menu_id=draft.id, category=str(source_id),
                        ).pack(),
                    ))
                builder.row(InlineKeyboardButton(text="⬅️ Назад / Back", callback_data=f"menu:view:{draft.id}:"))
                keyboard = builder.as_markup()
                body = look_text(
                    language,
                    "Выберите два ранее одобренных образа. Для новой генерации потребуется отдельное согласие.",
                    "Оберіть два раніше схвалені образи. Для нової генерації потрібна окрема згода.",
                    "Choose two previously approved looks. New generation requires separate consent.",
                )
        await callback.answer()
        await callback.message.answer(body, reply_markup=keyboard, parse_mode="HTML")
    except (ValueError, OSError):
        await callback.answer("Образы недоступны / Looks unavailable", show_alert=True)


@router.callback_query(MenuAction.filter(F.action.in_({"recipe_library", "rate_order", "rate_value"})))
async def completed_order_extras(
    callback: CallbackQuery,
    callback_data: MenuAction,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if not _is_private(callback):
        await callback.answer("Откройте личный чат.", show_alert=True)
        return
    try:
        async with session_factory() as session:
            studio = MenuStudio(session)
            customer = await studio.owner(callback.from_user.id)
            menu = await studio.order(customer, callback_data.menu_id)
            language = customer.language
            if callback_data.action == "rate_value":
                await studio.rate(customer, menu.id, int(callback_data.category or "0"))
                await callback.answer(look_text(language, "Спасибо за оценку!", "Дякуємо за оцінку!", "Thank you for rating!"))
                return
            keyboard = InlineKeyboardBuilder()
            if callback_data.action == "rate_order":
                for score in range(1, 6):
                    keyboard.button(text=f"★ {score}", callback_data=MenuAction(
                        action="rate_value", menu_id=menu.id, category=str(score),
                    ))
                keyboard.adjust(5)
                title = look_text(language, "Оцените ваше меню", "Оцініть ваше меню", "Rate your menu")
            else:
                full = await MenuRepository(session).get(menu.id, full=True)
                for item in full.items:
                    if item.recipe and item.title != "—":
                        keyboard.row(InlineKeyboardButton(
                            text="♡ " + item.title[:55], callback_data=f"studio:recipes:save:{item.id}",
                        ))
                title = look_text(language, "Выберите рецепты для сохранения", "Оберіть рецепти для збереження", "Choose recipes to save")
            keyboard.row(InlineKeyboardButton(
                text=look_text(language, "⬅️ Назад", "⬅️ Назад", "⬅️ Back"), callback_data=f"menu:view:{menu.id}:",
            ))
        await callback.answer()
        await callback.message.answer(title, reply_markup=keyboard.as_markup())
    except ValueError:
        await callback.answer("Заказ недоступен / Order unavailable", show_alert=True)


@router.callback_query(F.data.startswith("studio:"))
async def studio_library(
    callback: CallbackQuery,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if not _is_private(callback):
        await callback.answer("Откройте личный чат.", show_alert=True)
        return
    try:
        _, kind, action, *args = callback.data.split(":")
        async with session_factory() as session:
            studio = MenuStudio(session)
            customer = await studio.owner(callback.from_user.id)
            language = customer.language
            if action in ("save", "remove"):
                await studio.change(customer, kind, int(args[0]), action == "save")
                await callback.answer(look_text(language, "Коллекция обновлена", "Колекцію оновлено", "Collection updated"))
                return
            if action == "show" and kind == "recipes":
                item_id = int(args[0])
                _, _, ids = await studio.entries(customer, kind)
                if item_id not in ids:
                    raise ValueError("Not saved")
                item = await studio.recipe(customer, item_id)
                body = "\n".join([item.title, "", *(item.ingredients or []), "", item.recipe])
                await session.commit()
                await callback.answer()
                for offset in range(0, len(body), 3500):
                    await callback.message.answer(body[offset:offset + 3500], parse_mode=None)
                return
            if action == "show" and kind == "looks":
                menu_id = int(args[0])
                _, _, ids = await studio.entries(customer, kind)
                if menu_id not in ids:
                    raise ValueError("Not saved")
                paths = await studio.portraits(customer, menu_id)
                if not paths:
                    raise ValueError("Files unavailable")
                await callback.answer()
                for path in paths:
                    await callback.bot.send_photo(callback.from_user.id, FSInputFile(path))
                return
            if action != "list":
                raise ValueError("Unknown action")
            _, _, ids = await studio.entries(customer, kind)
            keyboard = InlineKeyboardBuilder()
            for menu_id in ids[:20]:
                try:
                    if kind == "recipes":
                        item = await studio.recipe(customer, menu_id)
                        entry_label = item.title[:60]
                    else:
                        await studio.order(customer, menu_id)
                        entry_label = f"#{menu_id}"
                except ValueError:
                    continue
                target = f"menu:view:{menu_id}:" if kind == "favorites" else f"studio:{kind}:show:{menu_id}"
                keyboard.row(
                    InlineKeyboardButton(text=with_icon(entry_label, {"recipes": "🍳", "favorites": "♡", "looks": "🖼"}.get(kind, "📦")), callback_data=target),
                    InlineKeyboardButton(text="✕", callback_data=f"studio:{kind}:remove:{menu_id}"),
                )
            keyboard.row(InlineKeyboardButton(
                text=look_text(language, "⬅️ Назад", "⬅️ Назад", "⬅️ Back"), callback_data="home_orders",
            ))
            title = (
                look_text(language, "♡ Избранные меню", "♡ Обрані меню", "♡ Favorite menus")
                if kind == "favorites" else
                look_text(language, "♡ Мои рецепты", "♡ Мої рецепти", "♡ My recipes") if kind == "recipes" else
                look_text(language, "✦ Мои образы", "✦ Мої образи", "✦ My looks")
            )
        await callback.answer()
        await callback.message.answer(title, reply_markup=keyboard.as_markup())
    except (ValueError, IndexError):
        await callback.answer("Материалы недоступны / Materials unavailable", show_alert=True)


@router.callback_query(F.data == "orders_menus")
async def history_callback(
        callback: CallbackQuery,
        session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if not isinstance(callback.message, Message) or callback.message.chat.type != "private":
        await callback.answer(_private_history_hint(callback.from_user.language_code), show_alert=True)
        return
    await send_history(
        callback.message,
        session_factory,
        telegram_user_id=callback.from_user.id,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pl:"))
async def personal_look_gallery(callback: CallbackQuery, pipeline: MenuPipeline, state: FSMContext):
    language = callback.from_user.language_code or "ru"
    if not isinstance(callback.message, Message) or callback.message.chat.type != "private":
        await callback.answer()
        return
    if not pipeline.settings.menu_personal_look_enabled:
        await callback.answer(look_text(language, "Personal Look недоступен", "Personal Look недоступний", "Personal Look is unavailable"), show_alert=True)
        return
    try:
        _, raw_id, role, action, *args = callback.data.split(":")
        menu_id = int(raw_id)
        if role not in ("cover", "spread") or action not in ("view", "select", "settings", "option", "set", "confirm", "generate", "approve", "group", "presets", "preset", "reset", "mode", "note", "copy", "initial"):
            await callback.answer(look_text(language, "Действие пока недоступно", "Дія поки недоступна", "Action unavailable"), show_alert=True)
            return
        async with async_session_maker() as session:
            customer = await session.scalar(select(Customer).where(
                Customer.telegram_user_id == callback.from_user.id
            ))
            if customer is None:
                raise ValueError("Customer unavailable")
            language = customer.language
            store = PortraitReviewStore(session, username=callback.from_user.username or "")
            if action == "note":
                review = await store.read(menu_id, customer.id)
                if review.approved or review.pending_role:
                    raise ValueError("Review locked")
                await session.commit()
                await state.set_state(PremiumMenuStates.waiting_for_look_note)
                await state.update_data(look_menu_id=menu_id, look_role=role)
                await callback.answer()
                await callback.message.answer(look_text(language, "Напишите пожелания (до 300 символов).", "Напишіть побажання (до 300 символів).", "Enter your preferences (up to 300 characters)."))
                return
            if action == "mode":
                await store.set_mode(menu_id, customer.id, args[0])
                await session.commit()
                await callback.answer()
                await callback.message.edit_reply_markup(reply_markup=None)
                if args[0] == "manual":
                    await callback.message.answer(look_text(language, "Настройте обложку, затем разворот.", "Налаштуйте обкладинку, потім розворот.", "Customize the cover, then the spread."), reply_markup=appearance_keyboard(menu_id, "cover", {}, language, initial=True))
                else:
                    await pipeline.submit(menu_id, callback.from_user.id)
                return
            if action == "initial":
                ready = await store.confirm_initial(menu_id, customer.id, role)
                await session.commit()
                await callback.answer()
                if ready:
                    await callback.message.edit_reply_markup(reply_markup=None)
                    await pipeline.submit(menu_id, callback.from_user.id)
                else:
                    other = "spread" if role == "cover" else "cover"
                    _, appearances, _, _ = await store.initial_setup(menu_id, customer.id)
                    await session.commit()
                    await callback.message.answer(look_text(language, "Настройте второй образ.", "Налаштуйте другий образ.", "Customize the other portrait."), reply_markup=appearance_keyboard(menu_id, other, appearances.get(other, {}), language, initial=True))
                return
            if action == "approve":
                await store.approve(menu_id, customer.id)
                await session.commit()
                await callback.answer(look_text(language, "Портреты утверждены", "Портрети затверджено", "Portraits approved"))
                await pipeline.submit(menu_id, callback.from_user.id)
                return
            if action == "generate":
                menu = await session.get(Menu, menu_id)
                if menu is None or menu.customer_id != customer.id:
                    raise ValueError("Order unavailable")
                choices, note = await store.change(
                    menu_id, customer.id,
                    lambda review, payload: (dict(payload.get("appearance", {}).get(role, {})), payload.get("notes", {}).get(role, "")),
                )
                source = Path(getattr(menu, f"{role}_photo_path"))
                prompt = portrait_prompt(menu.meal_period or "dinner", menu.menu_mood or "romantic", cover=role == "cover")
                customer_id = customer.id
                await session.commit()
                await callback.answer(look_text(language, "Создаём новый образ", "Створюємо новий образ", "Creating a new look"))
                service = PortraitRevisionService(
                    pipeline.session_factory, pipeline.image_service, pipeline.settings.uploads_dir,
                )
                try:
                    await service.generate(
                        menu_id=menu_id, customer_id=customer_id, telegram_id=callback.from_user.id,
                        role=role, source=source, base_prompt=prompt, choices=choices, note=note,
                    )
                except Exception:
                    logger.exception("Personal Look revision failed")
                    await callback.message.answer(look_text(language, "Не удалось создать новый образ. Предыдущие варианты сохранены.", "Не вдалося створити новий образ. Попередні варіанти збережено.", "Could not create a new look. Previous versions are saved."))
                    return
                review = await store.read(menu_id, customer_id)
                index = review.variants[role].index(review.selected[role])
                await session.commit()
                await callback.message.answer_photo(
                    FSInputFile(review.selected[role]),
                    reply_markup=gallery_keyboard(menu_id, role, review, index, language),
                )
                return
            if action in ("settings", "option", "set", "confirm", "group", "presets", "preset", "reset", "copy"):
                def configure(review, payload):
                    if review.approved or review.pending_role or (payload.get("initial_setup") == "ready" and not all(review.variants.values())):
                        raise ValueError("Review locked")
                    if payload.get("initial_setup") == "editing" and action in ("set", "reset", "copy", "preset"):
                        payload["initial_confirmed"] = [part for part in payload.get("initial_confirmed", []) if part != role]
                    choices = payload.setdefault("appearance", {}).setdefault(role, {})
                    if action == "copy":
                        other = "spread" if role == "cover" else "cover"
                        choices.clear()
                        choices.update(payload["appearance"].get(other, {}))
                        notes = payload.setdefault("notes", {})
                        notes[role] = notes.get(other, "")
                    if action == "reset":
                        choices.clear()
                        payload.setdefault("notes", {}).pop(role, None)
                    if action == "preset":
                        choices.clear()
                        choices.update(PRESETS[args[0]])
                    if action == "set":
                        category, value = map(int, args)
                        if not 0 <= category < len(OPTIONS):
                            raise ValueError("Unknown category")
                        key = tuple(OPTIONS)[category]
                        if not 0 <= value < len(OPTIONS[key]):
                            raise ValueError("Unknown option")
                        choices[key] = OPTIONS[key][value]
                    return dict(choices), -1 if review.included_revisions == -1 else review.remaining

                choices, remaining = await store.change(menu_id, customer.id, configure)
                note = await store.change(menu_id, customer.id, lambda review, payload: payload.get("notes", {}).get(role, ""))
                initial_state, _, _, _ = await store.initial_setup(menu_id, customer.id)
                initial = initial_state == "editing"
                await session.commit()
                if action == "confirm":
                    keyboard = summary_keyboard(menu_id, role, remaining, language, initial=initial)
                elif action == "option":
                    keyboard = option_keyboard(menu_id, role, int(args[0]), language, choices)
                elif action == "presets":
                    keyboard = preset_keyboard(menu_id, role, language)
                elif action == "group":
                    group = int(args[0])
                    if not 0 <= group < len(GROUPS):
                        raise ValueError("Unknown group")
                    keyboard = appearance_keyboard(menu_id, role, choices, language, group=group, initial=initial)
                elif action == "set":
                    key = tuple(OPTIONS)[int(args[0])]
                    group = next(i for i, (_, keys) in enumerate(GROUPS) if key in keys)
                    keyboard = appearance_keyboard(menu_id, role, choices, language, group=group, initial=initial)
                else:
                    keyboard = appearance_keyboard(menu_id, role, choices, language, initial=initial)
                await callback.answer()
                send_settings = callback.message.edit_text if callback.message.text else callback.message.answer
                title = look_text(language, "Студия образа", "Студія образу", "Look studio")
                part = look_text(language, "Обложка", "Обкладинка", "Cover") if role == "cover" else look_text(language, "Разворот", "Розворот", "Inside spread")
                title += f" / {part}"
                if action in ("group", "set", "option"):
                    group_index = int(args[0]) if action == "group" else next(i for i, (_, keys) in enumerate(GROUPS) if tuple(OPTIONS)[int(args[0])] in keys)
                    title += f" / {group_index + 1}/4 · {look_text(language, *GROUPS[group_index][0])}"
                    if action == "option":
                        title += f" / {look_label(tuple(OPTIONS)[int(args[0])], language)}"
                body = title + f"\n\n✓ {len(choices)}/{len(OPTIONS)} · " + look_text(language, "Осталось попыток", "Залишилося спроб", "Attempts remaining") + f": {'∞' if remaining == -1 else remaining}"
                if action == "confirm":
                    body += "\n\n" + "\n".join(f"{'✓' if key in choices else '○'} {look_label(key, language)}: {look_label(choices[key], language) if key in choices else look_text(language, 'Автоматически', 'Автоматично', 'Automatic')}" for key in OPTIONS)
                    if note:
                        body += "\n\n" + look_text(language, "Пожелания: ", "Побажання: ", "Preferences: ") + note
                try:
                    await send_settings(body, reply_markup=keyboard, parse_mode=None)
                except TelegramBadRequest as exc:
                    if "message is not modified" not in str(exc):
                        raise
                return
            index = int(args[0])
            if action == "select":
                review = await store.choose(menu_id, customer.id, role, index)
            else:
                review = await store.read(menu_id, customer.id)
            keyboard = gallery_keyboard(menu_id, role, review, index, language)
            path = Path(review.variants[role][index]).resolve()
            folder = (get_settings().uploads_dir / str(menu_id)).resolve()
            if not path.is_relative_to(folder) or not path.is_file():
                raise ValueError("Portrait unavailable")
            await session.commit()
        await callback.answer()
        await callback.message.answer_photo(
            FSInputFile(path),
            caption=f"Personal Look · {index + 1}/{len(review.variants[role])}",
            reply_markup=keyboard,
        )
    except (ValueError, IndexError, KeyError):
        await callback.answer(look_text(language, "Портрет недоступен", "Портрет недоступний", "Portrait unavailable"), show_alert=True)


@router.message(PremiumMenuStates.waiting_for_look_note, F.text)
async def receive_look_note(message: Message, state: FSMContext):
    data = await state.get_data()
    menu_id, role = data.get("look_menu_id"), data.get("look_role")
    async with async_session_maker() as session:
        customer = await session.scalar(select(Customer).where(Customer.telegram_user_id == message.from_user.id))
        if customer is None or role not in ("cover", "spread") or not menu_id:
            await state.clear()
            return
        language = customer.language
        note = message.text.strip()
        if len(note) > 300:
            await message.answer(look_text(language, "Максимум 300 символов.", "Максимум 300 символів.", "Maximum 300 characters."))
            return

        def save(review, payload):
            if review.approved or review.pending_role or (payload.get("initial_setup") == "ready" and not all(review.variants.values())):
                raise ValueError("Review locked")
            payload["initial_confirmed"] = [part for part in payload.get("initial_confirmed", []) if part != role]
            payload.setdefault("notes", {})[role] = note
            return dict(payload.get("appearance", {}).get(role, {})), payload.get("initial_setup") == "editing"

        try:
            choices, initial = await PortraitReviewStore(session, username=message.from_user.username or "").change(menu_id, customer.id, save)
            await session.commit()
        except ValueError:
            await state.clear()
            await message.answer(look_text(language, "Образ недоступен.", "Образ недоступний.", "Look unavailable."))
            return
    await state.clear()
    await message.answer(look_text(language, "✓ Пожелания сохранены", "✓ Побажання збережено", "✓ Preferences saved"), reply_markup=appearance_keyboard(menu_id, role, choices, language, initial=initial))


@router.callback_query(F.data.startswith("menu:"))
async def unknown_menu_callback(callback: CallbackQuery) -> None:
    """Answer obsolete menu buttons rather than silently dropping updates.

    Registered after all supported menu actions. Never dispatches production,
    changes orders, or logs the raw callback (which may contain customer data).
    """
    logger.warning(
        "Unhandled Food_Porn menu callback; update_id=%s",
        callback.id,
    )
    await callback.answer(
        "Эта кнопка больше не действует. Откройте меню через /start "
        "или /history и выберите актуальный заказ.",
        show_alert=True,
    )
