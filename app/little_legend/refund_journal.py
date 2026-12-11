"""Append-only operator observations of merchant-confirmed refund totals.

Does not call the provider or change entitlement, production, or money movement.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    func,
    insert,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import WayForPayPayment
from app.little_legend.order_quotes import order_quotes

metadata = MetaData()
refund_entries = Table(
    "little_legend_refund_journal",
    metadata,
    Column("payment_id", Integer, ForeignKey("wayforpay_payments.id"), primary_key=True),
    Column("cumulative_minor", BigInteger, primary_key=True),
    Column("increment_minor", BigInteger, nullable=False),
    Column("recorded_by", String(100), nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        "increment_minor > 0 AND cumulative_minor >= increment_minor",
        name="ck_ll_refund_journal_amounts",
    ),
)


class RefundJournalError(ValueError):
    """A stale, ineligible, or out-of-range operator entry."""


def recordable_amount(*, payment, quote) -> int | None:
    """A genuine approved attempt for this quote; duplicate charges qualify separately."""
    amount = int(payment.amount * 100)
    if (
        payment.product != "little_legend" or payment.reference_id != str(quote["id"])
        or payment.telegram_user_id != quote["owner_id"] or payment.test_mode
        or not payment.grants_entitlement or payment.status != "approved"
        or payment.currency != "UAH" or quote["currency"] != payment.currency
        or amount != quote["price_minor"] or amount <= 0
    ):
        return None
    return amount


async def append_refund_observation(
    session: AsyncSession, *, quote_id: int, payment_id: int, cumulative_minor: int,
    expected_previous_minor: int, actor: str,
) -> bool:
    """Insert a newly observed total; a repeated saved total is a no-op."""
    payment = await session.get(WayForPayPayment, payment_id, with_for_update=True)
    quote = (await session.execute(
        select(order_quotes).where(order_quotes.c.id == quote_id)
    )).mappings().one_or_none()
    amount = recordable_amount(payment=payment, quote=quote) if payment and quote else None
    if amount is None:
        raise RefundJournalError("Нет подходящей подтверждённой попытки оплаты.")
    if not 0 < cumulative_minor <= amount:
        raise RefundJournalError("Общая сумма возврата должна быть не больше суммы этой попытки.")
    if await session.scalar(select(refund_entries.c.cumulative_minor).where(
        refund_entries.c.payment_id == payment_id,
        refund_entries.c.cumulative_minor == cumulative_minor,
    )) is not None:
        return False
    previous = (await session.scalar(
        select(func.max(refund_entries.c.cumulative_minor)).where(
            refund_entries.c.payment_id == payment_id,
        )
    )) or 0
    if expected_previous_minor != previous:
        raise RefundJournalError("Журнал изменился. Обновите сверку перед записью.")
    if cumulative_minor <= previous:
        raise RefundJournalError("Новая общая сумма должна быть больше уже записанной.")
    await session.execute(insert(refund_entries).values(
        payment_id=payment_id, cumulative_minor=cumulative_minor,
        increment_minor=cumulative_minor-previous, recorded_by=actor,
        recorded_at=datetime.now(UTC),
    ))
    return True
