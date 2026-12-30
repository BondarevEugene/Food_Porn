"""Additive CRM tables, separate from the bot's legacy metadata."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class CRMBase(DeclarativeBase):
    pass


class Expense(CRMBase):
    __tablename__ = "crm_expenses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    category: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(String(500))
    occurred_on: Mapped[date] = mapped_column(Date, index=True)
    created_by: Mapped[str] = mapped_column(String(100))
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    voided: Mapped[bool] = mapped_column(Boolean, default=False)
    void_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class Audit(CRMBase):
    __tablename__ = "crm_audit"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    actor: Mapped[str] = mapped_column(String(100), index=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )


class Integration(CRMBase):
    __tablename__ = "crm_integrations"
    provider: Mapped[str] = mapped_column(String(30), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    encrypted_secrets: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="not_configured")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    report: Mapped[dict | None] = mapped_column(JSON)


class AdDraft(CRMBase):
    __tablename__ = "crm_ad_drafts"

    code: Mapped[str] = mapped_column(String(24), primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    product: Mapped[str] = mapped_column(String(24))
    channel: Mapped[str] = mapped_column(String(24))
    meta_ad_id: Mapped[str | None] = mapped_column(String(30), unique=True, index=True)
    audience: Mapped[str] = mapped_column(String(160), default="")
    budget_uah: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    note: Mapped[str] = mapped_column(String(800), default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True,
    )


class AdStart(CRMBase):
    __tablename__ = "crm_ad_starts"
    __table_args__ = (Index("ix_crm_ad_starts_lookup", "lookup_hash", "last_started_at"),)

    code: Mapped[str] = mapped_column(
        String(24), ForeignKey("crm_ad_drafts.code", ondelete="CASCADE"), primary_key=True,
    )
    visitor_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    lookup_hash: Mapped[str | None] = mapped_column(String(64))
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clicked_create_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_gift_clicked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
    )


class AdMenuAttribution(CRMBase):
    __tablename__ = "crm_ad_menu_attributions"

    # The production migration adds the FK across the two metadata registries.
    menu_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(
        ForeignKey("crm_ad_drafts.code", ondelete="CASCADE"), index=True,
    )
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdGiftAttribution(CRMBase):
    __tablename__ = "crm_ad_gift_attributions"

    # Gift purchases are provisioned by CRM bootstrap, not the Alembic chain.
    purchase_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    code: Mapped[str] = mapped_column(
        ForeignKey("crm_ad_drafts.code", ondelete="CASCADE"), index=True,
    )


class AdCollageAttribution(CRMBase):
    __tablename__ = "crm_ad_collage_attributions"

    order_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(
        ForeignKey("crm_ad_drafts.code", ondelete="CASCADE"), index=True,
    )


class CustomerNote(CRMBase):
    __tablename__ = "crm_customer_notes"
    telegram_user_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[str] = mapped_column(String(100))


class GiftDraft(CRMBase):
    """Recoverable pre-payment gift selection; never represents a paid entitlement."""

    __tablename__ = "crm_gift_drafts"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_choice: Mapped[str | None] = mapped_column(String(16), nullable=True)
    style: Mapped[str] = mapped_column(String(20), nullable=False, default="dark")
    language: Mapped[str] = mapped_column(String(2), nullable=False, default="uk")
    goals: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    photo_paths: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    stage: Mapped[str] = mapped_column(String(24), nullable=False, default="photos")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class GiftPurchase(CRMBase):
    """Immutable quoted price of a requested gift bundle.

    This record is NOT a charge or a paid entitlement. Checkout integration
    must verify a provider receipt before changing its payment state.
    """

    __tablename__ = "crm_gift_purchases"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    request_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    product_choice: Mapped[str] = mapped_column(String(16), nullable=False)
    includes_collage: Mapped[bool] = mapped_column(Boolean, nullable=False)
    includes_video: Mapped[bool] = mapped_column(Boolean, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="UAH")
    collage_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    video_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    goals: Mapped[list] = mapped_column(JSON, nullable=False)
    photo_paths: Mapped[list] = mapped_column(JSON, nullable=False)
    visual_style: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="quoted")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class GiftPaymentReceipt(CRMBase):
    """One verified payment per quote, independent of delivery state.

    Uniqueness protects both a purchase and a provider charge from duplicate
    callback processing. Never insert this table from a client request.
    """

    __tablename__ = "crm_gift_payment_receipts"

    purchase_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_payment_id: Mapped[str] = mapped_column(
        String(180), unique=True, nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(UTC),
    )


class GiftFulfillment(CRMBase):
    """Durable generation state for one verified gift purchase."""

    __tablename__ = "crm_gift_fulfillments"

    purchase_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    wallpaper_order_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    video_order_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    collage_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    video_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class CRMLoginTicket(CRMBase):
    """One-time short-lived CRM sign-in proof issued in a private Telegram chat.

    Only a SHA-256 digest is stored; a stolen database row is not a login URL.
    """

    __tablename__ = "crm_login_tickets"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaxMonth(CRMBase):
    """One manually selected estimate rate per month, in basis points."""

    __tablename__ = "crm_tax_months"
    __table_args__ = (CheckConstraint("rate_bps BETWEEN 0 AND 10000", name="crm_tax_rate_range"),)
    month: Mapped[date] = mapped_column(Date, primary_key=True)
    rate_bps: Mapped[int | None] = mapped_column(Integer)
    updated_by: Mapped[str] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaxPayment(CRMBase):
    """An actual payment or its bookkeeping reversal; cash never moves here."""

    __tablename__ = "crm_tax_payments"
    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="crm_tax_amount_positive"),
        CheckConstraint("reverses_id IS NULL OR reverses_id <> id", name="crm_tax_no_self_reversal"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    month: Mapped[date] = mapped_column(Date, index=True)
    paid_on: Mapped[date] = mapped_column(Date)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str] = mapped_column(String(160), default="")
    reverses_id: Mapped[str | None] = mapped_column(ForeignKey("crm_tax_payments.id"), unique=True)
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


async def initialize_schema(engine) -> None:
    # Only additive CRM-owned tables are created. Existing bot tables and Alembic head
    # are never altered, avoiding the differing local migration chains.
    async with engine.begin() as connection:
        await connection.run_sync(CRMBase.metadata.create_all)


class DailyQualitySignal(CRMBase):
    """Anonymous daily event counter; no user, order, message or callback identifiers."""

    __tablename__ = "crm_daily_quality_signals"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    event: Mapped[str] = mapped_column(String(32), primary_key=True)
    count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class CRMQRChallenge(CRMBase):
    """One short-lived, browser-bound Telegram login request."""

    __tablename__ = "crm_qr_challenges"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    browser_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    remember: Mapped[bool] = mapped_column(Boolean, nullable=False)
    device_label: Mapped[str] = mapped_column(String(80), nullable=False)
    approved_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CRMTrustedSession(CRMBase):
    """Revocable browser credential; only its digest is held in Postgres."""

    __tablename__ = "crm_trusted_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    device_label: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
