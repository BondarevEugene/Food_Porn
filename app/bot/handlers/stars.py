"""Verify Telegram payment updates before unlocking any digital order."""
from __future__ import annotations

import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    PreCheckoutQuery,
)

from app.bot.handlers.wallpaper import language_for, send_paid_wallpaper_files, text_for
from app.config import get_settings
from app.crm.menu_archive_read import find_pdf
from app.database.models import FileKind, Menu, WallpaperOrder
from app.database.session import async_session_maker
from app.services.menu_delivery import telegram_document
from app.services.stars import parse_payload, payment_is_available, record_payment
from app.services.video_story_render import (
    VideoStoryAlreadyProcessing,
    render_verified_video_story,
)

router = Router(name="stars")
logger = logging.getLogger(__name__)


@router.pre_checkout_query()
async def stars_pre_checkout(query: PreCheckoutQuery) -> None:
    ref = parse_payload(query.invoice_payload)
    valid = (ref is not None and query.currency == "XTR"
             and query.total_amount == ref.stars and query.from_user.id == ref.owner_id)
    try:
        valid = valid and await payment_is_available(async_session_maker, ref)
    except Exception:
        logger.exception("Stars precheckout validation failed")
        valid = False
    await query.answer(ok=bool(valid), error_message=None if valid else
                       "Заказ или цена изменились. Откройте заказ и попробуйте снова.")


@router.message(F.successful_payment)
async def stars_success(message: Message) -> None:
    receipt = message.successful_payment
    ref = parse_payload(receipt.invoice_payload)
    if (ref is None or message.from_user is None or message.from_user.id != ref.owner_id
            or receipt.currency != "XTR" or receipt.total_amount != ref.stars):
        logger.error("Unexpected Stars receipt in message %s", message.message_id)
        return
    charge_id = receipt.telegram_payment_charge_id
    try:
        result = await record_payment(async_session_maker, ref, charge_id)
    except Exception:
        logger.exception("Could not persist Stars charge %s", charge_id)
        await message.answer("Оплата поступила, но выдача задержалась. Напишите /paysupport с номером заказа.")
        return
    if result == "duplicate":
        try:
            await message.bot.refund_star_payment(ref.owner_id, charge_id)
        except Exception:
            logger.exception("Refund of duplicate Stars charge %s failed", charge_id)
            await message.answer("Повторный платёж получен. Напишите /paysupport для возврата.")
        return
    if result == "same":
        return

    if ref.kind == "menu":
        async with async_session_maker() as session:
            menu = await session.get(Menu, ref.order_id)
            await session.refresh(menu, ["files"])
            paths = {file.kind: Path(file.path) for file in menu.files}
            pdf = paths.get(FileKind.PRINT_PDF)
            if pdf and not pdf.is_file():
                archive = await find_pdf(session, menu, get_settings().storage_root)
                if archive:
                    paths[FileKind.PRINT_PDF] = archive
        await message.answer("Оплата Stars подтверждена. Полный заказ открыт в Мастерской 💛")
        for kind in (FileKind.PRINT_PDF, FileKind.RECIPE_SHEET):
            path = paths.get(kind)
            if path and (not isinstance(path, Path) or path.is_file()):
                try:
                    await message.answer_document(await telegram_document(path))
                except Exception:
                    logger.exception("Could not send paid menu file %s for order %s", kind, ref.order_id)
    elif ref.kind == "video_story":
        await message.answer("Оплата відеоісторії підтверджена 💛 Створюю MP4.")
        try:
            output = await render_verified_video_story(
                async_session_maker, get_settings(), ref.order_id, ref.owner_id,
            )
        except VideoStoryAlreadyProcessing:
            await message.answer("Відео вже створюється. Перевірте замовлення трохи пізніше.")
        except Exception:
            logger.exception("Could not render paid video story %s", ref.order_id)
            await message.answer(
                "Оплату отримано, але створення відео не завершилося. "
                "Вкажіть номер замовлення через /paysupport для відновлення."
            )
        else:
            try:
                await message.answer_video(
                    FSInputFile(str(output)), caption="🎬 Ваша відеоісторія готова 💛"
                )
            except Exception:
                logger.exception("Could not send paid video story %s", ref.order_id)
                await message.answer(
                    "MP4 створено, але Telegram не зміг надіслати файл. "
                    "Він доступний у вашому замовленні в Mini App."
                )
    else:
        # Update the durable Mini App job so an owner sees the files on refresh.
        root = get_settings().storage_root / "miniapp_jobs" / str(ref.owner_id)
        if root.is_dir():
            from app.miniapp.api import _read_job, _write_job
            for folder in root.iterdir():
                if not folder.is_dir():
                    continue
                try:
                    job = _read_job(ref.owner_id, folder.name)
                    if job.get("order_id") == ref.order_id:
                        job["status"] = "ready"
                        _write_job(ref.owner_id, folder.name, job)
                except Exception:
                    logger.exception("Could not update Mini App job %s", folder.name)
        if message.chat.type != "private" or message.chat.id != ref.owner_id:
            return
        settings = get_settings()
        lang = language_for(message.from_user)
        try:
            async with async_session_maker() as session:
                order = await session.get(WallpaperOrder, ref.order_id)
                if order is None or order.telegram_user_id != ref.owner_id or not order.paid:
                    return
                is_telegram_order = order.source_channel == "telegram"
                mobile, desktop = Path(order.mobile_path), Path(order.desktop_path)
            if not is_telegram_order:
                await message.answer("Оплата Stars подтверждена. Ваш подарок открыт в Мастерской 💛")
                return
            if not mobile.is_file() or not desktop.is_file():
                raise FileNotFoundError("Paid collage file unavailable")
            await send_paid_wallpaper_files(message, ref.order_id, mobile, desktop, settings, lang)
        except Exception:
            logger.exception("Could not send paid Stars collage %s", ref.order_id)
            await message.answer(
                text_for(
                    lang, "Оплату підтверджено. Не сплачуйте повторно: натисніть кнопку, щоб отримати файли.",
                    "Оплата подтверждена. Не платите повторно: нажмите кнопку, чтобы получить файлы.",
                    "Payment confirmed. Don’t pay again: tap below to retrieve your files.",
                ),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                    text=text_for(lang, "Отримати файли", "Получить файлы", "Get files"),
                    callback_data=f"check_pay_{ref.order_id}",
                )]]),
            )


@router.message(Command("paysupport"))
async def stars_support(message: Message) -> None:
    username = get_settings().admin_username.strip().lstrip("@")
    contact = f"@{username}" if username else "ответным сообщением в этот бот"
    await message.answer(f"Вопрос по оплате? Укажите номер заказа и ID платежа из чека: {contact}.")
