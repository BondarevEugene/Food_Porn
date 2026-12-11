"""
==========================================================
FOOD_PORN

Module: WayForPay Hosted Checkout
Layer: Application Service

Responsibilities:
    - Build signed hosted-payment requests without touching card data
    - Verify callbacks and CHECK_STATUS responses with HMAC-MD5
    - Create isolated, idempotent checkout attempts for both products
==========================================================
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.crm.models import GiftPaymentReceipt, GiftPurchase
from app.database.models import Menu, MenuStatus, VideoStoryOrder, WallpaperOrder, WayForPayPayment
from app.database.repositories import WayForPayPaymentRepository

logger = logging.getLogger(__name__)

WAYFORPAY_CHECKOUT_URL = "https://secure.wayforpay.com/pay"
WAYFORPAY_API_URL = "https://api.wayforpay.com/api"

# Public sandbox merchant published in the official WayForPay documentation.
# It is deliberately not a production credential.
TEST_MERCHANT_ACCOUNT = "test_merch_n1"
TEST_MERCHANT_SECRET = "flk3409refn54t54t*FNJRET"
PRODUCTS = frozenset({"menu", "wallpaper", "video_story", "gift_purchase", "little_legend"})


_BOOK_PAYMENT_IN_FLIGHT = frozenset({"inprocessing", "pending", "waitingauthcomplete"})


def book_payment_in_flight(status: str | None) -> bool:
    return (status or "").strip().casefold() in _BOOK_PAYMENT_IN_FLIGHT


class WayForPayError(RuntimeError):
    """The checkout request or provider response failed closed."""


@dataclass(frozen=True)
class WayForPayCredentials:
    account: str
    secret: str
    domain: str
    public_base_url: str


def _money(value: Decimal | str | float) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:
        raise WayForPayError("Invalid WayForPay amount") from exc
    if amount <= 0:
        raise WayForPayError("WayForPay amount must be positive")
    return amount


def _amount_text(value: Decimal | str | float) -> str:
    return f"{_money(value):.2f}"


def _signature(secret: str, values: list[Any]) -> str:
    source = ";".join(str(value) for value in values)
    return hmac.new(secret.encode("utf-8"), source.encode("utf-8"), hashlib.md5).hexdigest()


class WayForPayService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def credentials(self) -> WayForPayCredentials:
        account = self.settings.wayforpay_merchant_account.strip()
        secret = self.settings.wayforpay_merchant_secret_key.get_secret_value().strip()
        if self.settings.wayforpay_test_mode:
            account = account or TEST_MERCHANT_ACCOUNT
            secret = secret or TEST_MERCHANT_SECRET

        base = self.settings.public_base_url.strip().rstrip("/")
        if not base and self.settings.miniapp_url:
            parsed_miniapp = urlparse(self.settings.miniapp_url.strip())
            if parsed_miniapp.scheme and parsed_miniapp.netloc:
                base = f"{parsed_miniapp.scheme}://{parsed_miniapp.netloc}"
        if not base:
            railway_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
            if railway_domain:
                base = f"https://{railway_domain}"

        parsed = urlparse(base)
        domain = self.settings.wayforpay_merchant_domain.strip()
        domain = urlparse(domain).netloc if "://" in domain else domain
        domain = domain.strip().strip("/") or (parsed.hostname or "")
        if not account or not secret:
            raise WayForPayError("WayForPay merchant credentials are not configured")
        if parsed.scheme != "https" or not parsed.hostname:
            raise WayForPayError("PUBLIC_BASE_URL must be a public HTTPS address")
        if not domain:
            raise WayForPayError("WAYFORPAY_MERCHANT_DOMAIN is not configured")
        return WayForPayCredentials(account, secret, domain, base)

    @property
    def ready(self) -> bool:
        try:
            self.credentials()
        except WayForPayError:
            return False
        return True

    def price_for(self, product: str) -> Decimal:
        if product == "menu":
            return _money(self.settings.wayforpay_menu_price_uah)
        if product == "wallpaper":
            return _money(self.settings.wayforpay_wallpaper_price_uah)
        if product in {"gift_purchase", "little_legend"}:
            raise WayForPayError("Product requires an immutable database quote")
        if product == "video_story":
            if self.settings.wayforpay_video_story_price_uah is None:
                raise WayForPayError("Video story price is not configured")
            return _money(self.settings.wayforpay_video_story_price_uah)
        raise WayForPayError("Unsupported WayForPay product")

    def checkout_url(self, payment: WayForPayPayment) -> str:
        credentials = self.credentials()
        return f"{credentials.public_base_url}/payments/wayforpay/checkout/{payment.checkout_token}"

    def _require_book_checkout_mode(self, *, test_mode: bool) -> None:
        settings = self.settings
        if test_mode != settings.wayforpay_test_mode:
            raise WayForPayError("Little Legend payment mode mismatch")
        if not test_mode:
            if settings.app_env == "pilot":
                raise WayForPayError("Live Little Legend checkout is disabled in pilot")
            if not settings.little_legend_live_checkout_enabled:
                raise WayForPayError("Live Little Legend checkout is not enabled")
        else:
            from app.little_legend.gift_package import test_gift_checkout_enabled

            if not test_gift_checkout_enabled(settings):
                raise WayForPayError("Little Legend checkout requires the sandbox merchant")

    async def create_checkout(
        self,
        session: AsyncSession,
        *,
        telegram_user_id: int,
        product: str,
        reference_id: str | int,
        description: str,
        grants_entitlement: bool = True,
        amount_override: Decimal | None = None,
    ) -> tuple[WayForPayPayment, str]:
        if product not in PRODUCTS:
            raise WayForPayError("Unsupported WayForPay product")
        if product == "little_legend":
            self._require_book_checkout_mode(test_mode=self.settings.wayforpay_test_mode)
        self.credentials()
        if product == "gift_purchase":
            if not grants_entitlement:
                raise WayForPayError("Gift purchase requires an entitlement-bearing payment")
            purchase = await session.get(GiftPurchase, str(reference_id))
            if (
                purchase is None
                or purchase.telegram_user_id != telegram_user_id
                or purchase.status != "quoted"
                or purchase.currency != "UAH"
                or amount_override is None
                or _money(amount_override) != purchase.total_amount
            ):
                raise WayForPayError("Gift purchase quote is missing, paid or mismatched")
        if product == "little_legend":
            from app.little_legend.order_quotes import order_quotes
            from app.little_legend.payment_entitlement import has_verified_entitlement

            if not grants_entitlement or amount_override is None:
                raise WayForPayError("Little Legend requires an entitlement-bearing quote")
            try:
                quote_id = int(reference_id)
            except (ValueError, TypeError) as exc:
                raise WayForPayError("Invalid Little Legend quote ID") from exc
            quote = (await session.execute(
                select(order_quotes).where(order_quotes.c.id == quote_id).with_for_update()
            )).mappings().one_or_none()
            if (
                quote is None
                or quote["owner_id"] != telegram_user_id
                or quote["edition"] != "digital"
                or quote["status"] != "quoted"
                or quote["currency"] != "UAH"
                or _money(amount_override) != Decimal(quote["price_minor"]) / 100
            ):
                raise WayForPayError("Little Legend quote owner or price mismatch")
            if await has_verified_entitlement(session, quote_id=quote_id, owner_id=telegram_user_id):
                raise WayForPayError("Little Legend quote is already paid")
            in_flight = (await session.scalars(
                select(WayForPayPayment).where(
                    WayForPayPayment.product == "little_legend",
                    WayForPayPayment.reference_id == str(quote_id),
                    WayForPayPayment.telegram_user_id == telegram_user_id,
                    WayForPayPayment.test_mode == self.settings.wayforpay_test_mode,
                    WayForPayPayment.grants_entitlement.is_(True),
                    WayForPayPayment.amount == _money(amount_override),
                    WayForPayPayment.currency == "UAH",
                    WayForPayPayment.status != "approved",
                    func.lower(WayForPayPayment.transaction_status).in_(_BOOK_PAYMENT_IN_FLIGHT),
                ).order_by(WayForPayPayment.id.desc()).limit(1)
            )).first()
            if in_flight is not None:
                return in_flight, self.checkout_url(in_flight)
        amount = _money(amount_override) if amount_override is not None else self.price_for(product)
        if amount <= 0:
            raise WayForPayError("Checkout amount must be positive")
        repository = WayForPayPaymentRepository(session)
        existing = await repository.latest_for_product(
            product, str(reference_id), telegram_user_id
        )
        if (
            existing is not None
            and existing.status in {"pending", "approved"}
            and existing.amount == amount
            and existing.test_mode == self.settings.wayforpay_test_mode
            and existing.grants_entitlement == grants_entitlement
        ):
            return existing, self.checkout_url(existing)

        suffix = secrets.token_hex(5)
        payment = await repository.create(
            telegram_user_id=telegram_user_id,
            product=product,
            reference_id=str(reference_id),
            order_reference=f"fp_{product}_{reference_id}_{suffix}",
            checkout_token=secrets.token_urlsafe(32),
            amount=amount,
            description=description,
            test_mode=self.settings.wayforpay_test_mode,
            grants_entitlement=grants_entitlement,
        )
        return payment, self.checkout_url(payment)

    def form_fields(self, payment: WayForPayPayment) -> dict[str, str | list[str]]:
        if payment.product == "little_legend":
            self._require_book_checkout_mode(test_mode=payment.test_mode)
        credentials = self.credentials()
        order_date = int(payment.created_at.timestamp()) if payment.created_at else int(time.time())
        product_name = [payment.description]
        product_count = ["1"]
        product_price = [_amount_text(payment.amount)]
        signature_values: list[Any] = [
            credentials.account,
            credentials.domain,
            payment.order_reference,
            order_date,
            _amount_text(payment.amount),
            payment.currency,
            *product_name,
            *product_count,
            *product_price,
        ]
        return {
            "merchantAccount": credentials.account,
            "merchantAuthType": "SimpleSignature",
            "merchantDomainName": credentials.domain,
            "merchantSignature": _signature(credentials.secret, signature_values),
            "orderReference": payment.order_reference,
            "orderDate": str(order_date),
            "amount": _amount_text(payment.amount),
            "currency": payment.currency,
            "productName[]": product_name,
            "productPrice[]": product_price,
            "productCount[]": product_count,
            "returnUrl": f"{credentials.public_base_url}/payments/wayforpay/return",
            "serviceUrl": f"{credentials.public_base_url}/payments/wayforpay/webhook",
        }

    def verify_provider_payload(
        self, payment: WayForPayPayment, payload: dict[str, Any]
    ) -> bool:
        credentials = self.credentials()
        try:
            amount = _money(payload["amount"])
        except (KeyError, WayForPayError):
            return False
        if (
            str(payload.get("merchantAccount", "")) != credentials.account
            or str(payload.get("orderReference", "")) != payment.order_reference
            or str(payload.get("currency", "")) != payment.currency
            or amount != payment.amount
        ):
            return False
        values = [
            payload.get("merchantAccount", ""),
            payload.get("orderReference", ""),
            payload.get("amount", ""),
            payload.get("currency", ""),
            payload.get("authCode", ""),
            payload.get("cardPan", ""),
            payload.get("transactionStatus", ""),
            payload.get("reasonCode", ""),
        ]
        expected = _signature(credentials.secret, values)
        return hmac.compare_digest(expected, str(payload.get("merchantSignature", "")))

    def callback_ack(self, order_reference: str) -> dict[str, str | int]:
        credentials = self.credentials()
        timestamp = int(time.time())
        status = "accept"
        return {
            "orderReference": order_reference,
            "status": status,
            "time": timestamp,
            "signature": _signature(
                credentials.secret, [order_reference, status, timestamp]
            ),
        }

    async def check_status(self, payment: WayForPayPayment) -> dict[str, Any]:
        credentials = self.credentials()
        payload = {
            "transactionType": "CHECK_STATUS",
            "merchantAccount": credentials.account,
            "orderReference": payment.order_reference,
            "merchantSignature": _signature(
                credentials.secret, [credentials.account, payment.order_reference]
            ),
            "apiVersion": 1,
        }
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(WAYFORPAY_API_URL, json=payload)
            response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise WayForPayError("WayForPay status response is not an object")
        if not self.verify_provider_payload(payment, data):
            # Diagnostic metadata is deliberately limited to response keys and
            # provider status/reason codes. Never log PAN, signatures, tokens,
            # API credentials or the complete provider response.
            reason_code = str(data.get("reasonCode", ""))[:24]
            transaction_status = str(data.get("transactionStatus", ""))[:40]
            has_signature = bool(data.get("merchantSignature"))
            logger.warning(
                "WayForPay CHECK_STATUS could not be authenticated: "
                "order=%s signed=%s reason_code=%s transaction_status=%s",
                payment.order_reference,
                has_signature,
                reason_code or "-",
                transaction_status or "-",
            )
            raise WayForPayError(
                "WayForPay status reply has no valid payment signature"
            )
        return data


def safe_provider_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep diagnostics without persisting even masked cardholder data."""
    allowed = {
        "merchantAccount",
        "orderReference",
        "amount",
        "currency",
        "authCode",
        "transactionStatus",
        "reasonCode",
        "reason",
        "processingDate",
        "fee",
    }
    return {key: payload[key] for key in allowed if key in payload}

async def wayforpay_entitlement_is_active(
    session: AsyncSession,
    payment: WayForPayPayment,
) -> bool:
    """Return True only when this exact WayForPay attempt owns the order."""
    if payment.status != "approved":
        return False

    if payment.product == "little_legend":
        if payment.test_mode or not payment.grants_entitlement:
            return False
        from app.little_legend.payment_entitlement import has_verified_entitlement

        try:
            quote_id = int(payment.reference_id)
        except (TypeError, ValueError):
            return False
        return await has_verified_entitlement(
            session, quote_id=quote_id, owner_id=payment.telegram_user_id,
            provider_reference=payment.order_reference,
        )

    if not payment.grants_entitlement:
        return True
    if payment.product == "gift_purchase":
        purchase = await session.get(GiftPurchase, payment.reference_id)
        receipt = await session.get(GiftPaymentReceipt, payment.reference_id)
        return bool(
            purchase and receipt
            and purchase.telegram_user_id == payment.telegram_user_id
            and purchase.status == "paid"
            and receipt.provider == "wayforpay"
            and receipt.provider_payment_id == payment.order_reference
            and receipt.amount == payment.amount
            and receipt.currency == payment.currency
        )

    try:
        reference_id = int(payment.reference_id)
    except (TypeError, ValueError):
        return False

    if payment.product == "menu":
        menu = await session.get(Menu, reference_id)
        if menu is None:
            return False

        await session.refresh(menu, ["customer"])

        return (
            menu.customer.telegram_user_id == payment.telegram_user_id
            and menu.is_paid
            and menu.payment_system == "wayforpay"
            and menu.payment_id == payment.order_reference
        )

    if payment.product == "wallpaper":
        order = await session.get(WallpaperOrder, reference_id)
        if order is None:
            return False

        return (
            order.telegram_user_id == payment.telegram_user_id
            and order.paid
            and order.payment_system == "wayforpay"
            and order.payment_id == payment.order_reference
        )

    if payment.product == "video_story":
        order = await session.get(VideoStoryOrder, reference_id)
        return bool(
            order
            and order.telegram_user_id == payment.telegram_user_id
            and order.status in {"paid", "queued", "processing", "ready"}
            and order.payment_system == "wayforpay"
            and order.payment_reference == payment.order_reference
            and order.paid_at is not None
        )

    return False

async def apply_verified_payment(
    session: AsyncSession,
    payment: WayForPayPayment,
    payload: dict[str, Any],
) -> bool:
    """
    Persist a verified provider response.

    True means this exact WayForPay attempt owns the entitlement.
    False means the provider did not approve the payment or the order
    was already paid by another payment attempt/provider.
    """
    if payment.product not in PRODUCTS:
        raise WayForPayError("Unsupported WayForPay product")
    if payment.product == "little_legend":
        # Webhook and manual Check Status share one locked current row.
        await session.refresh(payment, with_for_update=True)

    transaction_status = str(payload.get("transactionStatus", ""))
    if payment.product == "little_legend" and book_payment_in_flight(transaction_status):
        # A hold or bank check is not a decline, nor a licence to create another attempt.
        # Late transitional callbacks must not rewind a confirmed payment.
        if payment.status != "approved":
            payment.transaction_status = transaction_status[:40]
            payment.status = "pending"
            payment.reason_code = str(payload.get("reasonCode", ""))[:40] or None
            payment.provider_payload = safe_provider_payload(payload)
            payment.error_message = None
        await session.commit()
        return False
    payment.transaction_status = transaction_status[:40]
    payment.reason_code = str(payload.get("reasonCode", ""))[:40] or None
    payment.provider_payload = safe_provider_payload(payload)

    if transaction_status != "Approved":
        if payment.status != "approved":
            payment.status = "failed"
            payment.error_message = str(
                payload.get("reason", transaction_status)
            )[:1000]

        await session.commit()
        return False

    if payment.product == "little_legend" and payment.test_mode:
        # Sandbox approvals must never unlock billable book production.
        payment.status = "approved"
        payment.provider_payment_id = str(
            payload.get("authCode") or payment.order_reference
        )[:120]
        payment.paid_at = payment.paid_at or datetime.now(UTC)
        payment.error_message = "sandbox_only_no_entitlement"
        await session.commit()
        return False

    if not payment.grants_entitlement:
        if payment.product == "little_legend":
            raise WayForPayError("Little Legend payment does not grant entitlement")
        payment.status = "approved"
        payment.provider_payment_id = str(
            payload.get("authCode") or payment.order_reference
        )[:120]
        payment.error_message = None
        payment.paid_at = payment.paid_at or datetime.now(UTC)

        await session.commit()
        return True

    if payment.product == "little_legend":
        from sqlalchemy import insert

        from app.little_legend.order_quotes import order_quotes
        from app.little_legend.payment_entitlement import (
            PaymentEvidence,
            evidence_matches_quote,
            receipts,
        )

        try:
            quote_id = int(payment.reference_id)
        except (TypeError, ValueError) as exc:
            raise WayForPayError("Invalid Little Legend quote ID") from exc
        quote = (await session.execute(
            select(order_quotes).where(order_quotes.c.id == quote_id).with_for_update()
        )).mappings().one_or_none()
        if quote is None:
            raise WayForPayError("Little Legend quote missing")
        evidence = PaymentEvidence(
            quote_id=quote_id,
            owner_id=payment.telegram_user_id,
            provider="wayforpay",
            provider_reference=payment.order_reference,
            amount_minor=int(payment.amount * 100),
            currency=payment.currency,
        )
        if not evidence_matches_quote(evidence, dict(quote)):
            raise WayForPayError("Little Legend quote owner or amount mismatch")
        previous = (await session.execute(
            select(receipts).where(receipts.c.quote_id == quote_id)
        )).mappings().one_or_none()
        same_attempt = bool(
            previous
            and previous["provider"] == "wayforpay"
            and previous["provider_reference"] == payment.order_reference
            and previous["owner_id"] == payment.telegram_user_id
            and previous["amount_minor"] == evidence.amount_minor
            and previous["currency"] == evidence.currency
        )
        if previous is None:
            await session.execute(insert(receipts).values(
                quote_id=quote_id,
                owner_id=evidence.owner_id,
                provider=evidence.provider,
                provider_reference=evidence.provider_reference,
                amount_minor=evidence.amount_minor,
                currency=evidence.currency,
                verified_at=datetime.now(UTC),
            ))
            same_attempt = True
        payment.status = "approved"
        payment.provider_payment_id = str(
            payload.get("authCode") or payment.order_reference
        )[:120]
        payment.paid_at = payment.paid_at or datetime.now(UTC)
        payment.error_message = (
            None if same_attempt else "duplicate_payment: manual refund required"
        )
        if same_attempt:
            from app.little_legend.fulfillment_queue import request_paid_fulfillment

            await request_paid_fulfillment(
                session, quote_id=quote_id, owner_id=payment.telegram_user_id
            )
        await session.commit()
        return same_attempt

    if payment.product == "gift_purchase":
        # The webhook caller has already checked the WayForPay HMAC signature.
        # Both the charge attempt and the immutable quote/receipt are committed
        # in one database transaction, not through a second session.
        purchase = await session.get(
            GiftPurchase, payment.reference_id, with_for_update=True
        )
        if (
            purchase is None
            or purchase.telegram_user_id != payment.telegram_user_id
            or purchase.total_amount != payment.amount
            or purchase.currency != payment.currency
        ):
            raise WayForPayError("Gift purchase owner or price mismatch")
        receipt = await session.get(GiftPaymentReceipt, purchase.id)
        if receipt is not None:
            same = (
                receipt.provider == "wayforpay"
                and receipt.provider_payment_id == payment.order_reference
                and receipt.amount == payment.amount
                and receipt.currency == payment.currency
            )
            payment.status = "approved"
            payment.provider_payment_id = str(
                payload.get("authCode") or payment.order_reference
            )[:120]
            payment.paid_at = payment.paid_at or datetime.now(UTC)
            payment.error_message = None if same else "duplicate_payment: manual refund required"
            await session.commit()
            return same
        if purchase.status != "quoted":
            raise WayForPayError("Gift purchase is no longer payable")
        reused = await session.scalar(
            select(GiftPaymentReceipt.purchase_id).where(
                GiftPaymentReceipt.provider_payment_id == payment.order_reference
            )
        )
        if reused is not None:
            raise WayForPayError("Gift payment reference already used")
        session.add(GiftPaymentReceipt(
            purchase_id=purchase.id,
            provider="wayforpay",
            provider_payment_id=payment.order_reference,
            amount=payment.amount,
            currency=payment.currency,
        ))
        purchase.status = "paid"
        payment.status = "approved"
        payment.provider_payment_id = str(
            payload.get("authCode") or payment.order_reference
        )[:120]
        payment.error_message = None
        payment.paid_at = payment.paid_at or datetime.now(UTC)
        await session.commit()
        return True

    try:
        reference_id = int(payment.reference_id)
    except (TypeError, ValueError) as exc:
        raise WayForPayError("Invalid payment reference") from exc

    # Lock the actual product row before deciding who owns its entitlement.
    if payment.product == "menu":
        product = await session.get(
            Menu, reference_id, with_for_update=True
        )
        if product is None:
            raise WayForPayError("Menu no longer exists")

        await session.refresh(product, ["customer"])

        if product.customer.telegram_user_id != payment.telegram_user_id:
            raise WayForPayError("Payment owner mismatch")

        already_paid = product.is_paid
        existing_provider = product.payment_system
        existing_payment_id = product.payment_id

    elif payment.product == "wallpaper":
        product = await session.get(
            WallpaperOrder, reference_id, with_for_update=True
        )
        if product is None:
            raise WayForPayError("Gift order no longer exists")

        if product.telegram_user_id != payment.telegram_user_id:
            raise WayForPayError("Gift order owner mismatch")

        already_paid = product.paid
        existing_provider = product.payment_system
        existing_payment_id = product.payment_id

    elif payment.product == "video_story":
        product = await session.get(VideoStoryOrder, reference_id, with_for_update=True)
        if product is None:
            raise WayForPayError("Video story order no longer exists")
        if product.telegram_user_id != payment.telegram_user_id:
            raise WayForPayError("Video story owner mismatch")
        if product.status == "refunded":
            raise WayForPayError("Refunded video story cannot be activated")
        if product.amount != payment.amount or product.currency != payment.currency:
            raise WayForPayError("Video story payment amount mismatch")
        already_paid = product.status in {"paid", "queued", "processing", "ready"}
        existing_provider = product.payment_system
        existing_payment_id = product.payment_reference

    else:
        # Defensive guard. Never route unknown products to wallpaper.
        raise WayForPayError("Unsupported WayForPay product")

    # Record the real provider result even when another payment already
    # Record the real provider result, even if another payment owns the order.
    payment.status = "approved"
    payment.provider_payment_id = str(
        payload.get("authCode") or payment.order_reference
    )[:120]
    payment.paid_at = payment.paid_at or datetime.now(UTC)

    if already_paid:
        same_attempt = (
            existing_provider == "wayforpay"
            and existing_payment_id == payment.order_reference
        )

        if same_attempt:
            payment.error_message = None
        else:
            payment.error_message = (
                "duplicate_payment: provider approved this transaction, "
                f"but order is already paid via "
                f"{existing_provider or 'unknown'}; "
                "manual reconciliation/refund may be required"
            )

        await session.commit()
        return same_attempt

    payment.error_message = None

    # The product is not paid yet. This WayForPay attempt grants it.
    if payment.product == "menu":
        product.is_paid = True
        product.payment_id = payment.order_reference
        product.payment_system = "wayforpay"
        product.price_amount = payment.amount
        product.paid_at = datetime.now(UTC)
        product.status = MenuStatus.PAID
    elif payment.product == "video_story":
        product.status = "paid"
        product.payment_reference = payment.order_reference
        product.payment_system = "wayforpay"
        product.paid_at = datetime.now(UTC)
    else:
        product.paid = True
        product.payment_id = payment.order_reference
        product.payment_system = "wayforpay"
        product.amount = payment.amount
        product.paid_at = datetime.now(UTC)

    await session.commit()
    return True
