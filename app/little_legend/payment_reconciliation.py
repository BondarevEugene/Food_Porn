"""Read-only WayForPay reconciliation for one Little Legend quote."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import WayForPayPayment
from app.little_legend.order_quotes import order_quotes
from app.little_legend.payment_entitlement import (
    PaymentEvidence,
    evidence_matches_quote,
    receipts,
)
from app.little_legend.refund_journal import recordable_amount, refund_entries
from app.services.wayforpay import book_payment_in_flight


def _classify(payment: RowMapping, *, verified_reference: str | None, price_minor: int) -> str:
    status = (payment.transaction_status or "").strip().casefold()
    if payment.test_mode:
        return "sandbox"
    if status in {"refunded", "voided", "refundinprocessing"}:
        return "refund_review"
    if payment.status == "approved":
        if verified_reference == payment.order_reference:
            if int(payment.amount * 100) != price_minor or payment.currency != "UAH":
                return "missing_receipt_review"
            return "verified"
        if verified_reference:
            return "duplicate_charge_review"
        return "missing_receipt_review"
    if book_payment_in_flight(status):
        return "processing"
    if payment.status == "failed":
        return "failed"
    return "pending"


async def inspect_book_payments(session: AsyncSession, quote_id: int) -> dict | None:
    quote = (await session.execute(
        select(order_quotes).where(order_quotes.c.id == quote_id)
    )).mappings().one_or_none()
    if quote is None:
        return None
    receipt = (await session.execute(
        select(receipts).where(receipts.c.quote_id == quote_id)
    )).mappings().one_or_none()
    verified_reference = None
    if receipt is not None and evidence_matches_quote(PaymentEvidence(
        quote_id=receipt["quote_id"], owner_id=receipt["owner_id"], provider=receipt["provider"],
        provider_reference=receipt["provider_reference"], amount_minor=receipt["amount_minor"],
        currency=receipt["currency"],
    ), dict(quote)):
        verified_reference = receipt["provider_reference"]
    rows = (await session.execute(
        select(
            WayForPayPayment.id, WayForPayPayment.status, WayForPayPayment.created_at,
            WayForPayPayment.amount, WayForPayPayment.currency, WayForPayPayment.test_mode,
            WayForPayPayment.transaction_status, WayForPayPayment.order_reference,
            WayForPayPayment.product, WayForPayPayment.reference_id,
            WayForPayPayment.telegram_user_id, WayForPayPayment.grants_entitlement,
        ).where(
            WayForPayPayment.product == "little_legend",
            WayForPayPayment.reference_id == str(quote_id),
            WayForPayPayment.telegram_user_id == quote["owner_id"],
        ).order_by(WayForPayPayment.id.desc()).limit(41)
    )).mappings().all()
    visible = rows[:40]
    ids = [row.id for row in visible]
    totals, history = {}, []
    if ids:
        totals = dict((await session.execute(
            select(refund_entries.c.payment_id, func.max(refund_entries.c.cumulative_minor))
            .where(refund_entries.c.payment_id.in_(ids)).group_by(refund_entries.c.payment_id)
        )).all())
        history = [dict(row) for row in (await session.execute(
            select(refund_entries.c.payment_id, refund_entries.c.increment_minor,
                   refund_entries.c.cumulative_minor, refund_entries.c.recorded_at)
            .where(refund_entries.c.payment_id.in_(ids))
            .order_by(refund_entries.c.recorded_at.desc()).limit(20)
        )).mappings().all()]
    return {
        "quote_id": quote_id,
        "story_id": quote["story_id"],
        "price_minor": quote["price_minor"],
        "package": quote["package"],
        "base_price_minor": quote["price_minor"] - quote["gift_surcharge_minor"],
        "gift_surcharge_minor": quote["gift_surcharge_minor"],
        "currency": quote["currency"],
        "receipt_state": (
            "verified" if verified_reference else "mismatch" if receipt is not None else "missing"
        ),
        "limited": len(rows) > len(visible),
        "refund_history": history,
        "attempts": [{
            "id": payment.id,
            "state": _classify(payment, verified_reference=verified_reference, price_minor=quote["price_minor"]),
            "created_at": payment.created_at,
            "amount_minor": int(payment.amount * 100),
            "currency": payment.currency,
            "refunded_minor": totals.get(payment.id, 0),
            "refundable_minor": (
                recordable_amount(payment=payment, quote=quote) or 0
            ),
        } for payment in visible],
    }
