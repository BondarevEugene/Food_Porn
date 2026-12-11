"""Owner-only package checkout preview, anchored to a saved cover."""
from __future__ import annotations

from decimal import Decimal
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.bot.handlers.wallpaper import text_for
from app.config import get_settings
from app.database.session import async_session_maker
from app.little_legend.commercial_catalog import BookEdition
from app.little_legend.gift_package import (
    BookPackage,
    gift_prices,
    normalized_dedication,
    package_checkout_allowed,
    test_gift_checkout_enabled,
)
from app.little_legend.order_quotes import (
    BookOrderQuote,
    completed_cover_exists,
    create_order_quote,
    owned_digital_quote,
)
from app.little_legend.payment_entitlement import has_verified_entitlement
from app.services.wayforpay import WayForPayError, WayForPayService

router = Router(name="little_legend_gift")


class GiftPackageIntake(StatesGroup):
    dedication = State()
    confirmation = State()


async def _language(user) -> str:
    from app.bot.handlers.little_legend import little_legend_language

    return await little_legend_language(user)


def _button(text: str, data: str) -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton(text=text, callback_data=data)]


def _money(minor: int) -> str:
    return f"{minor // 100},{minor % 100:02d} ₴"


def _numbers(callback: CallbackQuery, suffix: str, size: int) -> tuple[int, ...] | None:
    parts = (callback.data or "").split(":")
    if (
        callback.message is None or callback.message.chat.type != "private"
        or callback.message.chat.id != callback.from_user.id
        or len(parts) != 3 + size or parts[:3] != ["ll", "gift", suffix]
    ):
        return None
    try:
        result = tuple(int(part) for part in parts[3:])
    except ValueError:
        return None
    if (
        not 0 < result[0] <= 2147483647 or not package_checkout_allowed(result[0])
        or any(not 0 < n <= 10_000_000 for n in result[1:])
    ):
        return None
    return result


def cover_package_keyboard(story_id: int, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[_button(
        text_for(lang, "📘 Обрати видання", "📘 Выбрать выпуск", "📘 Choose your edition"),
        f"ll:gift:options:{story_id}",
    )])


async def _show_quote(message: Message, quote: BookOrderQuote, lang: str) -> None:
    main = (
        text_for(lang, "📘 Звичайний випуск", "📘 Обычный выпуск", "📘 Standard edition")
        if quote.package == BookPackage.STANDARD else
        text_for(lang, "🎁 Подарунковий випуск", "🎁 Подарочный выпуск", "🎁 Gift edition")
    )
    number = text_for(lang, f"Рахунок №{quote.id}", f"Счёт №{quote.id}", f"Quote #{quote.id}")
    body = f"{main}\n{number} · {_money(quote.price_minor)}"
    if quote.gift_surcharge_minor:
        body += "\n" + text_for(
            lang, "Книга + подарункові доповнення", "Книга + подарочные дополнения", "Book + gift extras",
        ) + f": {_money(quote.base_price_minor)} + {_money(quote.gift_surcharge_minor)}"
    async with async_session_maker() as session:
        paid = await has_verified_entitlement(session, quote_id=quote.id, owner_id=quote.owner_id)
    rows = []
    if paid and quote.package == BookPackage.GIFT:
        rows.append(_button(
            text_for(lang, "🎧 Подарункові матеріали", "🎧 Подарочные материалы", "🎧 Gift extras"),
            f"ll:gift:deliver:{quote.story_id}",
        ))
    elif not paid and test_gift_checkout_enabled(get_settings()):
        rows.append(_button(
            text_for(lang, "Перейти до тестової оплати", "Перейти к тестовой оплате", "Continue to test checkout"),
            f"ll:gift:checkout:{quote.story_id}",
        ))
    rows.append(_button(
        text_for(lang, "⬅ До обкладинки", "⬅ К обложке", "⬅ Back to cover"),
        f"ll_art_photo:{quote.story_id}:0",
    ))
    await message.answer(body, parse_mode=None, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("ll:gift:options:"))
async def show_packages(callback: CallbackQuery) -> None:
    ids = _numbers(callback, "options", 1)
    if ids is None:
        await callback.answer(show_alert=True)
        return
    story_id = ids[0]
    owner_id = callback.from_user.id
    lang = await _language(callback.from_user)
    try:
        async with async_session_maker() as session:
            quote = await owned_digital_quote(session, story_id=story_id, owner_id=owner_id)
            if quote is None:
                if not await completed_cover_exists(session, story_id=story_id, owner_id=owner_id):
                    await callback.answer(text_for(
                        lang, "Спочатку відкрийте свою обкладинку.",
                        "Сначала откройте свою обложку.", "Open your cover first.",
                    ), show_alert=True)
                    return
                base, gift = await gift_prices(session)
    except ValueError:
        base, gift, quote = None, None, None
    await callback.answer()
    if quote is not None:
        await _show_quote(callback.message, quote, lang)
        return
    rows = []
    body = text_for(lang, "Який випуск зробимо?", "Какой выпуск сделаем?", "Which edition would you like?")
    if base is None:
        body += "\n" + text_for(lang, "Ціну ще не налаштовано.", "Цена ещё не настроена.", "Price is not configured yet.")
    else:
        label = text_for(lang, "Звичайний PDF", "Обычный PDF", "Standard PDF")
        rows.append(_button(f"📘 {label} · {_money(base)}", f"ll:gift:standard:{story_id}:{base}"))
    if gift is not None:
        label = text_for(lang, "Подарунковий", "Подарочный", "Gift edition")
        body += "\n\n" + text_for(
            lang,
            "Подарунок: PDF з присвятою та озвучений перший розділ.",
            "Подарок: PDF с посвящением и озвученная первая глава.",
            "Gift: PDF with a dedication and an audio recording of chapter one.",
        ) + "\n" + f"{_money(gift.base_minor)} + {_money(gift.surcharge_minor)} = {_money(gift.total_minor)}"
        rows.append(_button(
            f"🎁 {label} · {_money(gift.total_minor)}",
            f"ll:gift:dedication:{story_id}:{gift.base_minor}:{gift.surcharge_minor}",
        ))
    rows.append(_button(text_for(lang, "⬅ До обкладинки", "⬅ К обложке", "⬅ Back to cover"),
                        f"ll_art_photo:{story_id}:0"))
    await callback.message.answer(body, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


async def _quote_action(
    callback: CallbackQuery, *, story_id: int, base: int, surcharge: int = 0,
    dedication: str | None = None,
) -> bool:
    lang = await _language(callback.from_user)
    try:
        quote = await create_order_quote(
            owner_id=callback.from_user.id, story_id=story_id, edition=BookEdition.DIGITAL,
            package=BookPackage.GIFT if surcharge else BookPackage.STANDARD,
            dedication=dedication, expected_base_minor=base, expected_surcharge_minor=surcharge,
            require_cover=True,
        )
    except (PermissionError, ValueError):
        await callback.answer(text_for(
            lang, "Випуск або ціна змінилися. Відкрийте обкладинку ще раз.",
            "Выпуск или цена изменились. Откройте обложку ещё раз.",
            "Edition or price changed. Open the cover again.",
        ), show_alert=True)
        return False
    await callback.answer()
    await _show_quote(callback.message, quote, lang)
    return True


@router.callback_query(F.data.startswith("ll:gift:standard:"))
async def choose_standard(callback: CallbackQuery) -> None:
    ids = _numbers(callback, "standard", 2)
    if ids is None:
        await callback.answer(show_alert=True)
        return
    await _quote_action(callback, story_id=ids[0], base=ids[1])


@router.callback_query(F.data.startswith("ll:gift:dedication:"))
async def start_dedication(callback: CallbackQuery, state: FSMContext) -> None:
    ids = _numbers(callback, "dedication", 3)
    if ids is None:
        await callback.answer(show_alert=True)
        return
    story_id, base, surcharge = ids
    owner = callback.from_user.id
    async with async_session_maker() as session:
        available = await completed_cover_exists(session, story_id=story_id, owner_id=owner)
        existing = await owned_digital_quote(session, story_id=story_id, owner_id=owner)
    if not available or existing is not None:
        await callback.answer(show_alert=True)
        return
    await state.set_data({"story_id": story_id, "base": base, "surcharge": surcharge, "owner": owner})
    await state.set_state(GiftPackageIntake.dedication)
    lang = await _language(callback.from_user)
    await callback.answer()
    await callback.message.answer(
        text_for(lang,
                 "Напишіть коротку присвяту до 280 символів. Без контактів або адрес.",
                 "Напишите короткое посвящение до 280 символов. Без контактов или адресов.",
                 "Write a short dedication (up to 280 characters). No contact details or addresses."),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[_button(
            text_for(lang, "Скасувати", "Отменить", "Cancel"), f"ll:gift:cancel:{story_id}",
        )]),
    )


@router.callback_query(F.data.startswith("ll:gift:cancel:"))
async def cancel_dedication(callback: CallbackQuery, state: FSMContext) -> None:
    ids = _numbers(callback, "cancel", 1)
    data = await state.get_data()
    if ids is None or data.get("story_id") != ids[0] or data.get("owner") != callback.from_user.id:
        await callback.answer(show_alert=True)
        return
    if await state.get_state() not in {GiftPackageIntake.dedication.state, GiftPackageIntake.confirmation.state}:
        await callback.answer()
        return
    await state.clear()
    lang = await _language(callback.from_user)
    await callback.answer()
    await callback.message.answer(
        text_for(lang, "Нічого не збережено.", "Ничего не сохранено.", "Nothing was saved."),
        reply_markup=cover_package_keyboard(ids[0], lang),
    )


@router.message(GiftPackageIntake.dedication, Command("cancel"), F.chat.type == "private")
@router.message(GiftPackageIntake.confirmation, Command("cancel"), F.chat.type == "private")
async def cancel_dedication_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    lang = await _language(message.from_user)
    await message.answer(text_for(lang, "Присвяту скасовано.", "Посвящение отменено.", "Dedication cancelled."))


@router.message(GiftPackageIntake.dedication, F.chat.type == "private", F.text)
@router.message(GiftPackageIntake.confirmation, F.chat.type == "private", F.text)
async def read_dedication(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if message.from_user is None or data.get("owner") != message.from_user.id:
        return
    lang = await _language(message.from_user)
    try:
        dedication = normalized_dedication(message.text or "")
    except ValueError:
        await message.answer(text_for(
            lang, "Напишіть від 1 до 280 символів.", "Напишите от 1 до 280 символов.",
            "Write between 1 and 280 characters.",
        ))
        return
    await state.update_data(dedication=dedication)
    await state.set_state(GiftPackageIntake.confirmation)
    story_id = data["story_id"]
    total = _money(data["base"] + data["surcharge"])
    note = text_for(lang, "Зберегти випуск без списання", "Сохранить выпуск без списания", "Save without payment")
    await message.answer(
        f"<blockquote>{escape(dedication)}</blockquote>\n" + text_for(
            lang, f"Разом: {total}.", f"Итого: {total}.", f"Total: {total}.",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            _button(note, f"ll:gift:confirm:{story_id}"),
            _button(text_for(lang, "Скасувати", "Отменить", "Cancel"), f"ll:gift:cancel:{story_id}"),
        ]),
    )


@router.callback_query(GiftPackageIntake.confirmation, F.data.startswith("ll:gift:confirm:"))
async def confirm_gift(callback: CallbackQuery, state: FSMContext) -> None:
    ids = _numbers(callback, "confirm", 1)
    data = await state.get_data()
    if ids is None or data.get("owner") != callback.from_user.id or data.get("story_id") != ids[0]:
        await callback.answer(show_alert=True)
        return
    if await _quote_action(
        callback, story_id=ids[0], base=data["base"], surcharge=data["surcharge"],
        dedication=data["dedication"],
    ):
        await state.clear()


@router.callback_query(F.data.startswith("ll:gift:checkout:"))
async def open_package_checkout(callback: CallbackQuery) -> None:
    ids = _numbers(callback, "checkout", 1)
    settings = get_settings()
    if ids is None or not test_gift_checkout_enabled(settings):
        await callback.answer(show_alert=True)
        return
    owner = callback.from_user.id
    lang = await _language(callback.from_user)
    try:
        async with async_session_maker() as session:
            quote = await owned_digital_quote(session, story_id=ids[0], owner_id=owner)
            if quote is None:
                raise WayForPayError("Book not found")
            _, url = await WayForPayService(settings).create_checkout(
                session, telegram_user_id=owner, product="little_legend", reference_id=quote.id,
                description="Little Legend digital book", amount_override=Decimal(quote.price_minor) / 100,
            )
            await session.commit()
    except WayForPayError:
        await callback.answer(text_for(
            lang, "Тестова оплата поки недоступна.", "Тестовая оплата пока недоступна.",
            "Test checkout is not available yet.",
        ), show_alert=True)
        return
    await callback.answer()
    label = text_for(lang, "Відкрити WayForPay (тест)", "Открыть WayForPay (тест)", "Open WayForPay sandbox")
    await callback.message.answer(
        label,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, url=url)]]),
    )
