"""
==========================================================
FOOD_PORN

Module: WayForPay Telegram Handler
Layer: Presentation / Payments

Responsibilities:
    - Recheck a customer-owned WayForPay order server-to-server
    - Deliver digital files only after a signed Approved response
    - Keep repeated button presses idempotent
==========================================================
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.database.repositories import WayForPayPaymentRepository
from app.services.wayforpay import (
    WAYFORPAY_AUTO_DELIVERY_PRODUCTS,
    WayForPayService,
    apply_verified_payment,
    wayforpay_entitlement_is_active,
)

logger = logging.getLogger(__name__)
router = Router(name="wayforpay")


@router.callback_query(F.data.startswith("check_wayforpay:"))
async def check_wayforpay(
    callback: CallbackQuery,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    try:
        payment_id = int((callback.data or "").removeprefix("check_wayforpay:"))
    except ValueError:
        await callback.answer("Некоректний номер платежу.", show_alert=True)
        return

    async with session_factory() as session:
        repository = WayForPayPaymentRepository(session)
        payment = await repository.get_for_user(payment_id, callback.from_user.id)
        if payment is None:
            await callback.answer("Платіж WayForPay не знайдено.", show_alert=True)
            return

        if payment.status != "approved":
            try:
                payload = await WayForPayService(settings).check_status(payment)
                payment = await repository.get_for_user(payment_id, callback.from_user.id, lock=True)
                if payment is None:
                    await callback.answer("Платіж WayForPay не знайдено.", show_alert=True)
                    return
                owns_order = await apply_verified_payment(session, payment, payload)
            except Exception:
                logger.exception(
                    "WayForPay status check failed for %s",
                    payment.order_reference,
                )
                await callback.answer(
                    "Платіж поки не вдалося підтвердити. "
                    "Якщо ви ще не завершили оплату, спочатку відкрийте сторінку "
                    "WayForPay та завершіть її. Якщо кошти списано — "
                    "не платіть повторно; зверніться до підтримки з номером замовлення.",
                    show_alert=True,
                )
                return
            if payment.status != "approved":
                await callback.answer(
                    "WayForPay ще не підтвердив оплату.", show_alert=True
                )
                return
        else:
            # Статус провайдера не гарантує права на конкретне замовлення.
            owns_order = await wayforpay_entitlement_is_active(session, payment)

        if not owns_order:
            await callback.answer(
                "Платіж підтверджено, але замовлення вже оплачено іншим способом. "
                "Якщо кошти списано двічі, зверніться до підтримки.",
                show_alert=True,
            )
            return

        if payment.test_mode or not payment.grants_entitlement:
            await callback.answer("Тестовий платіж WayForPay підтверджено.")
            return

        if payment.product not in WAYFORPAY_AUTO_DELIVERY_PRODUCTS:
            await callback.answer(
                "Оплату підтверджено. Перевірте статус у картці замовлення."
            )
            return

        if payment.delivery_sent_at is not None:
            await callback.answer("Файли вже надіслано в цей чат.")
            return

        if payment.delivery_due_at is None:
            # Old approved orders aren't queued on deploy. A customer may still
            # recover their own paid order using the original button.
            payment = await repository.get_for_user(payment_id, callback.from_user.id, lock=True)
            if payment is None or not await wayforpay_entitlement_is_active(session, payment):
                await callback.answer("Не вдалося знайти оплачене замовлення.", show_alert=True)
                return
            if payment.delivery_sent_at is not None:
                await callback.answer("Файли вже надіслано в цей чат.")
                return
            if payment.delivery_due_at is None:
                payment.delivery_due_at = datetime.now(UTC)
                await session.commit()

        await callback.answer(
            "Оплату підтверджено. Бот надішле файли в цей чат. Не сплачуйте повторно.",
            show_alert=True,
        )
