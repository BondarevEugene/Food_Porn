"""Durable Telegram delivery for already confirmed WayForPay orders."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aiogram import Bot
from aiogram.types import FSInputFile, InputMediaDocument
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.crm.menu_archive_read import find_pdf
from app.database.models import FileKind, WayForPayPayment
from app.database.repositories import MenuRepository, WallpaperOrderRepository
from app.services.menu_delivery import telegram_document
from app.services.print_bundle import create_print_bundle
from app.services.wayforpay import WAYFORPAY_AUTO_DELIVERY_PRODUCTS, wayforpay_entitlement_is_active

logger = logging.getLogger(__name__)
Payment = WayForPayPayment
POLL_SECONDS = 5
RETRY_DELAY = timedelta(minutes=3)


def _document(path: Path, caption: str) -> InputMediaDocument:
    return InputMediaDocument(media=FSInputFile(path), caption=caption)


async def _documents(
    session: AsyncSession, payment: Payment, settings: Settings
) -> list[InputMediaDocument]:
    order_id = int(payment.reference_id)
    if payment.product == "menu":
        menu = await MenuRepository(session).get(order_id, full=True)
        if (
            menu is None
            or menu.source_channel != "telegram"
            or menu.customer.telegram_user_id != payment.telegram_user_id
        ):
            return []
        files = {file.kind: Path(file.path) for file in menu.files if file.path}
        pdf, recipe = files.get(FileKind.PRINT_PDF), files.get(FileKind.RECIPE_SHEET)
        if pdf and not pdf.is_file():
            pdf = await find_pdf(session, menu, settings.storage_root)
        if not (pdf and recipe and recipe.is_file()):
            return []
        return [
            InputMediaDocument(media=await telegram_document(pdf), caption="Ваш готовий електронний буклет 💛"),
            _document(recipe, "Рецепти та список покупок"),
        ]

    order = await WallpaperOrderRepository(session).get_for_user(
        order_id, payment.telegram_user_id
    )
    if (
        order is None
        or order.source_channel != "telegram"
        or not order.mobile_path
        or not order.desktop_path
    ):
        return []
    mobile, desktop = Path(order.mobile_path), Path(order.desktop_path)
    if not mobile.is_file() or not desktop.is_file():
        return []
    documents = [
        _document(mobile, "Заставка для телефона 💛"),
        _document(desktop, "Заставка для комп’ютера 💛"),
    ]
    try:
        archive = await asyncio.wait_for(
            asyncio.to_thread(
                create_print_bundle,
                order.id,
                mobile,
                desktop,
                width_mm=settings.print_poster_width_mm,
                height_mm=settings.print_poster_height_mm,
                dpi=settings.print_dpi,
            ),
            timeout=30,
        )
        documents.append(_document(archive, "Архів для друкарні"))
    except Exception:
        logger.exception("Could not create WayForPay print bundle for order %s", order.id)
    return documents


class WayForPayDeliveryWorker:
    def __init__(
        self, factory: async_sessionmaker[AsyncSession], bot: Bot, settings: Settings
    ) -> None:
        self.factory = factory
        self.bot = bot
        self.settings = settings
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self.task is None:
            self.task = asyncio.create_task(self._run(), name="wayforpay-delivery")

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                for _ in range(10):
                    if not await self.deliver_next():
                        break
            except Exception:
                logger.exception("WayForPay delivery worker iteration failed")

    async def deliver_next(self) -> bool:
        """Claim one due order; retries and concurrent workers share the same row."""
        async with self.factory() as session, session.begin():
            payment = await session.scalar(
                select(Payment)
                .where(
                    Payment.delivery_due_at <= datetime.now(UTC),
                    Payment.delivery_sent_at.is_(None),
                    Payment.status == "approved",
                    Payment.test_mode.is_(False),
                    Payment.grants_entitlement.is_(True),
                    Payment.product.in_(WAYFORPAY_AUTO_DELIVERY_PRODUCTS),
                )
                .order_by(Payment.delivery_due_at, Payment.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if payment is None:
                return False

            if not await wayforpay_entitlement_is_active(session, payment):
                payment.delivery_due_at = None
                return True

            try:
                documents = await _documents(session, payment, self.settings)
                if documents:
                    # One Telegram request for the bundle, not separate document sends.
                    await asyncio.wait_for(
                        self.bot.send_media_group(chat_id=payment.telegram_user_id, media=documents),
                        timeout=45,
                    )
                    payment.delivery_sent_at = datetime.now(UTC)
                    payment.delivery_due_at = None
                    return True
            except Exception:
                logger.exception("WayForPay files not delivered for payment %s", payment.id)

            payment.delivery_due_at = datetime.now(UTC) + RETRY_DELAY
            return True
