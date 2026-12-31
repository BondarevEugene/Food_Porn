"""Customer's saved wish collages. Checkout and delivery reuse the original order."""

from __future__ import annotations

import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers.wallpaper import language_for, send_paid_wallpaper_files, text_for
from app.config import Settings, get_settings
from app.database.models import WallpaperOrder, WayForPayPayment
from app.services.stars import OrderRef, create_invoice
from app.services.wayforpay import WayForPayService

router = Router(name="gift_history")
logger = logging.getLogger(__name__)
PAGE_SIZE = 8
MAX_ORDER_ID = 2_147_483_647


def _button(label: str, action: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=label, callback_data=action)


def _back(lang: str, action: str) -> InlineKeyboardButton:
    return _button(text_for(lang, "⬅️ Назад", "⬅️ Назад", "⬅️ Back"), action)


async def _private_lang(callback: CallbackQuery, state: FSMContext) -> str | None:
    user = callback.from_user
    lang = (await state.get_data()).get("ui_lang") or language_for(user)
    if not isinstance(callback.message, Message) or callback.message.chat.type != "private" or callback.message.chat.id != user.id:
        await callback.answer(text_for(
            lang, "Відкрийте замовлення в особистому чаті.",
            "Откройте заказы в личном чате.", "Open orders in a private chat.",
        ), show_alert=True)
        return None
    return lang


@router.callback_query(F.data == "home_orders")
async def orders_home(callback: CallbackQuery, state: FSMContext) -> None:
    lang = await _private_lang(callback, state)
    if lang is None:
        return
    await callback.answer()
    await callback.message.answer(
        text_for(lang, "📦 Мої замовлення", "📦 Мои заказы", "📦 My orders"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [_button(text_for(lang, "🍽 Меню", "🍽 Меню", "🍽 Menus"), "orders_menus")],
            [_button(text_for(lang, "✨ Карти бажань", "✨ Карты желаний", "✨ Wish collages"), "gift_orders")],
            [_back(lang, "back_to_products")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^gift_orders(?::[1-9][0-9]{0,9})?$"))
async def list_gift_orders(
    callback: CallbackQuery, state: FSMContext, session_factory: async_sessionmaker[AsyncSession],
) -> None:
    lang = await _private_lang(callback, state)
    if lang is None:
        return
    _, _, before = callback.data.partition(":")
    query = select(WallpaperOrder.id, WallpaperOrder.paid, WallpaperOrder.created_at).where(
        WallpaperOrder.telegram_user_id == callback.from_user.id,
        WallpaperOrder.source_channel == "telegram",
    )
    if before:
        query = query.where(WallpaperOrder.id < min(int(before), MAX_ORDER_ID))
    async with session_factory() as session:
        items = (await session.execute(query.order_by(WallpaperOrder.id.desc()).limit(PAGE_SIZE + 1))).all()

    gift_label = text_for(lang, "Карта бажань", "Карта желаний", "Wish collage")
    rows = []
    for order_id, paid, created_at in items[:PAGE_SIZE]:
        status = text_for(lang, "Оплачено", "Оплачено", "Paid") if paid else text_for(
            lang, "Очікує оплати", "Ждёт оплаты", "Unpaid",
        )
        rows.append([_button(f"{gift_label} №{order_id} · {created_at:%d.%m} · {status}", f"gift_order:{order_id}")])
    if len(items) > PAGE_SIZE:
        rows.append([_button(
            text_for(lang, "Раніші замовлення", "Более ранние заказы", "Earlier orders"),
            f"gift_orders:{items[PAGE_SIZE - 1][0]}",
        )])
    if before:
        rows.append([_button(text_for(lang, "Останні замовлення", "Последние заказы", "Recent orders"), "gift_orders")])
    rows.append([_back(lang, "home_orders")])
    await callback.answer()
    await callback.message.answer(
        text_for(lang, "✨ Карти бажань", "✨ Карты желаний", "✨ Wish collages") if items else text_for(
            lang, "Тут ще немає карт бажань.", "Здесь пока нет карт желаний.", "No wish collages here yet.",
        ), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def _files(order: WallpaperOrder) -> tuple[Path, Path] | None:
    if not order.mobile_path or not order.desktop_path:
        return None
    mobile, desktop = Path(order.mobile_path), Path(order.desktop_path)
    return (mobile, desktop) if mobile.is_file() and desktop.is_file() else None


async def _order(session, order_id: int, owner: int, *, lock: bool = False) -> WallpaperOrder | None:
    if order_id > MAX_ORDER_ID:
        return None
    query = select(WallpaperOrder).where(
        WallpaperOrder.id == order_id, WallpaperOrder.telegram_user_id == owner,
        WallpaperOrder.source_channel == "telegram",
    )
    return await session.scalar(query.with_for_update() if lock else query)


def _missing(lang: str) -> str:
    return text_for(lang, "Замовлення не знайдено.", "Заказ не найден.", "Order not found.")


def _unavailable_files(lang: str) -> str:
    return text_for(
        lang, "Файли недоступні. Не сплачуйте. Напишіть /paysupport і вкажіть номер замовлення.",
        "Файлы недоступны. Не платите. Напишите /paysupport и укажите номер заказа.",
        "Files are unavailable. Don’t pay. Use /paysupport with your order number.",
    )


@router.callback_query(F.data.regexp(r"^gift_order:[1-9][0-9]{0,9}$"))
async def view_gift_order(
    callback: CallbackQuery, state: FSMContext, session_factory: async_sessionmaker[AsyncSession],
) -> None:
    lang = await _private_lang(callback, state)
    if lang is None:
        return
    order_id = int(callback.data.split(":")[1])
    async with session_factory() as session:
        order = await _order(session, order_id, callback.from_user.id)
        if order is None:
            await callback.answer(_missing(lang), show_alert=True)
            return
        paid, files_exist = order.paid, _files(order) is not None
        free_order = order.payment_system in {"free", "vip", "vip_bypass"}
    title = text_for(lang, "Карта бажань", "Карта желаний", "Wish collage")
    rows = []
    if not files_exist:
        hint = _unavailable_files(lang)
    elif paid:
        hint = (text_for(lang, "Готово. Доступ безкоштовний.", "Готово. Доступ бесплатный.",
                         "Ready. Free access.") if free_order else text_for(
            lang, "Уже оплачено. Повторної оплати не потрібно.",
            "Уже оплачено. Повторная оплата не нужна.", "Already paid. You don’t need to pay again."))
        rows.append([_button(text_for(lang, "⬇️ Завантажити знову", "⬇️ Скачать снова", "⬇️ Download again"),
                             f"gift_redownload:{order_id}")])
    elif get_settings().public_free_generation_enabled:
        hint = text_for(lang, "Нові платежі вимкнено. Ви можете створити новий колаж безкоштовно.",
                        "Новые платежи отключены. Вы можете создать новый коллаж бесплатно.",
                        "New payments are paused. You can create a new collage for free.")
    else:
        hint = text_for(lang, "Колаж готовий і чекає оплати.", "Коллаж готов и ждёт оплаты.",
                        "Your collage is ready and awaiting payment.")
        rows.append([_button(text_for(lang, "Оплатити", "Оплатить", "Pay"), f"gift_recheckout:{order_id}")])
    rows.append([_back(lang, "gift_orders")])
    await callback.answer()
    await callback.message.answer(f"{title} №{order_id}\n\n{hint}",
                                  reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.regexp(r"^gift_redownload:[1-9][0-9]{0,9}$"))
async def redownload_gift(
    callback: CallbackQuery, state: FSMContext, settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    lang = await _private_lang(callback, state)
    if lang is None:
        return
    order_id = int(callback.data.split(":")[1])
    async with session_factory() as session:
        order = await _order(session, order_id, callback.from_user.id)
        if order is None or not order.paid:
            await callback.answer(_missing(lang), show_alert=True)
            return
        files = _files(order)
    if files is None:
        await callback.answer(_unavailable_files(lang), show_alert=True)
        return
    await callback.answer()
    try:
        await send_paid_wallpaper_files(callback.message, order_id, *files, settings, lang)
    except Exception:
        logger.warning("Could not resend the purchased collage")
        await callback.message.answer(text_for(
            lang, "Не вдалося надіслати файли. Спробуйте ще раз або напишіть /paysupport.",
            "Не удалось отправить файлы. Попробуйте ещё раз или напишите /paysupport.",
            "Unable to send the files. Try again or use /paysupport.",
        ))


@router.callback_query(F.data.regexp(r"^gift_recheckout:[1-9][0-9]{0,9}$"))
async def reopen_gift_checkout(
    callback: CallbackQuery, state: FSMContext, settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    lang = await _private_lang(callback, state)
    if lang is None:
        return
    if settings.public_free_generation_enabled:
        await callback.answer(text_for(lang, "Нові платежі вимкнено.", "Новые платежи отключены.",
                                       "New payments are paused."), show_alert=True)
        return
    order_id = int(callback.data.split(":")[1])
    owner = callback.from_user.id
    service = WayForPayService(settings)
    rows = []
    async with session_factory() as session:
        order = await _order(session, order_id, owner, lock=True)
        if order is None:
            await callback.answer(_missing(lang), show_alert=True)
            return
        if order.paid:
            await callback.answer(text_for(
                lang, "Уже оплачено. Відкрийте замовлення й завантажте файли.",
                "Уже оплачено. Откройте заказ и скачайте файлы.",
                "Already paid. Open the order to download the files.",
            ), show_alert=True)
            return
        if _files(order) is None:
            await callback.answer(_unavailable_files(lang), show_alert=True)
            return
        stars = order.stars_amount
        latest = await session.scalar(select(WayForPayPayment).where(
            WayForPayPayment.product == "wallpaper", WayForPayPayment.reference_id == str(order_id),
            WayForPayPayment.telegram_user_id == owner,
            WayForPayPayment.test_mode.is_(False), WayForPayPayment.grants_entitlement.is_(True),
        ).order_by(
            (WayForPayPayment.status == "approved").desc(),
            WayForPayPayment.id.desc(),
        ).limit(1))
        if latest and latest.status == "approved":
            await callback.answer(text_for(
                lang, "Платіж уже підтверджено. Не сплачуйте повторно; напишіть /paysupport.",
                "Платёж уже подтверждён. Не платите повторно; напишите /paysupport.",
                "Payment already confirmed. Don’t pay again; use /paysupport.",
            ), show_alert=True)
            return
        if service.ready and not settings.wayforpay_test_mode:
            try:
                if latest and latest.status == "pending":
                    attempt, url = latest, service.checkout_url(latest)
                else:
                    attempt, url = await service.create_checkout(
                        session, telegram_user_id=owner, product="wallpaper", reference_id=order_id,
                        description=f"Food Porn digital gift #{order_id}",
                        amount_override=latest.amount if latest else None,
                    )
                rows.extend([
                    [InlineKeyboardButton(text=f"💳 WayForPay · {attempt.amount:.2f} UAH", url=url)],
                    [_button(text_for(lang, "Перевірити WayForPay", "Проверить WayForPay", "Check WayForPay"),
                             f"check_wayforpay:{attempt.id}")],
                ])
            except Exception:
                logger.warning("Could not reopen WayForPay collage checkout")
    await callback.answer()
    if stars and stars > 0:
        try:
            url = await create_invoice(callback.bot, OrderRef("wallpaper", order_id, owner, stars))
            rows.extend([
                [InlineKeyboardButton(text=f"⭐ {stars} Stars", url=url)],
                [_button(text_for(lang, "Перевірити Stars", "Проверить Stars", "Check Stars"),
                         f"check_pay_{order_id}")],
            ])
        except Exception:
            logger.warning("Could not reopen Stars collage checkout")
    copy = text_for(lang, "Оберіть спосіб оплати. Сплачуйте тільки один раз.",
                    "Выберите способ оплаты. Оплачивайте только один раз.",
                    "Choose a payment method. Pay only once.") if rows else text_for(
        lang, "Оплата зараз недоступна. Збережене замовлення не змінено.",
        "Оплата пока недоступна. Сохранённый заказ не изменён.",
        "Payment is currently unavailable. Your saved order has not changed.",
    )
    rows.append([_back(lang, f"gift_order:{order_id}")])
    await callback.message.answer(copy, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
