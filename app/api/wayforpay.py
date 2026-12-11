"""
==========================================================
FOOD_PORN

Module: WayForPay HTTP Endpoints
Layer: Transport / Payment API

Responsibilities:
    - Serve a short-lived hosted-checkout bridge page
    - Verify signed provider callbacks before granting entitlement
    - Apply approved payments atomically and idempotently
==========================================================
"""

from __future__ import annotations

import html
import logging
from typing import Any

from aiogram import Bot
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.background import BackgroundTask

from app.config import get_settings
from app.crm.models import GiftPaymentReceipt, GiftPurchase
from app.database.models import Menu, VideoStoryOrder, WallpaperOrder, WayForPayPayment
from app.database.repositories import WayForPayPaymentRepository
from app.database.session import async_session_maker
from app.services.gift_delivery import deliver_paid_gift
from app.services.gift_fulfillment import GiftFulfillmentBusy, process_paid_gift_purchase
from app.services.wayforpay import (
    WAYFORPAY_CHECKOUT_URL,
    WayForPayError,
    WayForPayService,
    apply_verified_payment,
    book_payment_in_flight,
    wayforpay_entitlement_is_active,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/payments/wayforpay", tags=["WayForPay"])


def _checkout_document(fields: dict[str, str | list[str]]) -> str:
    inputs: list[str] = []
    for name, value in fields.items():
        values = value if isinstance(value, list) else [value]
        for item in values:
            inputs.append(
                f'<input type="hidden" name="{html.escape(name, quote=True)}" value="{html.escape(str(item), quote=True)}">'
            )
    return f"""<!doctype html>
<html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>WayForPay · Food Porn</title>
<style>body{{margin:0;background:#11100f;color:#f2dfbf;font-family:system-ui;display:grid;place-items:center;min-height:100vh}}
.card{{max-width:520px;padding:36px;text-align:center;border:1px solid #735f43;border-radius:22px;background:#1b1815}}
button{{border:0;border-radius:14px;padding:15px 24px;background:#d2a65e;color:#17120c;font-weight:800;font-size:16px}}</style>
</head><body><main class="card"><h1>Безпечна оплата</h1><p>Переходимо на захищену сторінку WayForPay…</p>
<form id="checkout" method="post" action="{WAYFORPAY_CHECKOUT_URL}">{''.join(inputs)}
<button type="submit">Перейти до оплати</button></form></main>
<script>window.setTimeout(function(){{document.getElementById('checkout').submit()}},350);</script></body></html>"""


async def _payload(request: Request) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in content_type:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        form = await request.form()
        return dict(form)
    except (ValueError, RuntimeError):
        return {}


async def _product_is_paid(payment: WayForPayPayment) -> bool:
    async with async_session_maker() as session:
        if payment.product == "gift_purchase":
            purchase = await session.get(GiftPurchase, payment.reference_id)
            receipt = await session.get(GiftPaymentReceipt, payment.reference_id)
            return bool(
                purchase and purchase.status == "paid"
                and purchase.telegram_user_id == payment.telegram_user_id
                and receipt is not None
            )
        try:
            reference_id = int(payment.reference_id)
        except (TypeError, ValueError):
            return False

        if payment.product == "little_legend":
            from app.little_legend.payment_entitlement import has_verified_entitlement

            return await has_verified_entitlement(
                session, quote_id=reference_id, owner_id=payment.telegram_user_id
            )

        if payment.product == "menu":
            record = await session.get(Menu, reference_id)
            return bool(record and record.is_paid)

        if payment.product == "wallpaper":
            record = await session.get(WallpaperOrder, reference_id)
            return bool(record and record.paid)

        if payment.product == "video_story":
            record = await session.get(VideoStoryOrder, reference_id)
            return bool(
                record
                and record.telegram_user_id == payment.telegram_user_id
                and record.status in {"paid", "queued", "processing", "ready"}
                and record.payment_system == "wayforpay"
                and record.payment_reference == payment.order_reference
            )

        return False


_PRIVATE_PAYMENT_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def _check_book_payment_mode(payment: WayForPayPayment, service: WayForPayService) -> None:
    if payment.product != "little_legend":
        return
    settings = service.settings
    if settings.app_env == "pilot" and not payment.test_mode:
        raise HTTPException(409, "Live Little Legend payments are disabled in pilot")
    if payment.test_mode != settings.wayforpay_test_mode:
        raise HTTPException(409, "Little Legend payment mode mismatch")


@router.get("/checkout/{checkout_token}", response_class=HTMLResponse)
async def checkout(checkout_token: str) -> HTMLResponse:
    settings = get_settings()
    service = WayForPayService(settings)
    async with async_session_maker() as session:
        payment = await WayForPayPaymentRepository(session).by_checkout_token(checkout_token)
        if payment is None:
            raise HTTPException(404, "Payment link not found")
        _check_book_payment_mode(payment, service)
        if payment.product == "little_legend" and payment.status == "approved":
            if payment.test_mode:
                message = "Тестовий платіж. Кошти не списано, створення книги не запущено."
            elif await wayforpay_entitlement_is_active(session, payment):
                message = "Оплату вже підтверджено. Поверніться до Telegram."
            else:
                message = "Платіж потребує звірки. Не сплачуйте повторно."
            return HTMLResponse(f"<h2>{message}</h2>", headers=_PRIVATE_PAYMENT_HEADERS)
        if payment.status == "approved":
            return HTMLResponse("<h2>Оплату вже підтверджено. Поверніться до Telegram.</h2>")
        if payment.product == "little_legend" and book_payment_in_flight(payment.transaction_status):
            return HTMLResponse(
                "<h2>WayForPay перевіряє платіж. Не сплачуйте повторно.</h2>",
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
        if payment.status != "pending":
            raise HTTPException(409, "Payment link is no longer active")
        if not payment.test_mode and await _product_is_paid(payment):
            raise HTTPException(409, "Order is already paid")
        try:
            fields = service.form_fields(payment)
        except WayForPayError as exc:
            logger.error("WayForPay checkout configuration error: %s", exc)
            raise HTTPException(503, "Card payment is temporarily unavailable") from exc
    return HTMLResponse(
        _checkout_document(fields),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


async def _complete_paid_gift(purchase_id: str, bot) -> None:
    """Post-response processing; failures remain recoverable in PostgreSQL."""
    temporary_bot: Bot | None = None
    try:
        await process_paid_gift_purchase(
            async_session_maker, get_settings(), purchase_id
        )
        if bot is None:
            token = get_settings().bot_token
            if token and ":" in token:
                temporary_bot = Bot(token=token)
                bot = temporary_bot
        if bot is not None:
            await deliver_paid_gift(async_session_maker, bot, purchase_id)
    except GiftFulfillmentBusy:
        logger.info("Gift fulfillment already running: %s", purchase_id)
    except Exception:
        logger.exception("Paid gift processing failed: %s", purchase_id)
    finally:
        if temporary_bot is not None:
            await temporary_bot.session.close()


@router.post("/webhook")
async def webhook(request: Request) -> JSONResponse:
    payload = await _payload(request)
    order_reference = str(payload.get("orderReference", ""))
    if not order_reference:
        raise HTTPException(400, "Missing orderReference")
    service = WayForPayService(get_settings())
    pending_purchase: str | None = None
    async with async_session_maker() as session:
        repository = WayForPayPaymentRepository(session)
        payment = await repository.by_order_reference(order_reference, lock=True)
        if payment is not None:
            _check_book_payment_mode(payment, service)
        try:
            authenticated = payment is not None and service.verify_provider_payload(payment, payload)
        except WayForPayError as exc:
            logger.warning("WayForPay callback verification unavailable")
            raise HTTPException(503, "Payment verification is temporarily unavailable") from exc
        if payment is None or not authenticated:
            logger.warning("Rejected unsigned or mismatched WayForPay callback: %s", order_reference)
            raise HTTPException(400, "Invalid payment signature")

        try:
            activated = await apply_verified_payment(session, payment, payload)
        except WayForPayError as exc:
            raise HTTPException(409, str(exc)) from exc

        if (
            activated
            and getattr(payment, "product", None) == "gift_purchase"
            and not payment.test_mode
        ):
            # Only a signed provider approval schedules generation. A sandbox
            # callback must never initiate billable image API requests.
            pending_purchase = payment.reference_id

    background = (
        BackgroundTask(
            _complete_paid_gift, pending_purchase,
            getattr(request.app.state, "bot", None),
        )
        if pending_purchase else None
    )
    return JSONResponse(service.callback_ack(order_reference), background=background)


@router.get("/return", response_class=HTMLResponse)
async def payment_return() -> HTMLResponse:
    return HTMLResponse(
        """<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Food Porn · Payment</title><style>body{margin:0;background:#11100f;color:#f2dfbf;font-family:system-ui;display:grid;place-items:center;min-height:100vh}.card{max-width:520px;padding:38px;text-align:center;border:1px solid #735f43;border-radius:22px;background:#1b1815}</style></head>
<body><main class="card"><h1>Дякуємо 💛</h1><p>Поверніться до Telegram і натисніть «Перевірити оплату». Файли відкриються тільки після підтвердження банком.</p></main></body></html>""",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
