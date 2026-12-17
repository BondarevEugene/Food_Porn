"""Add Mini CRM management tax rates and actual tax payment records."""

import sqlalchemy as sa

from alembic import op

revision = "20261217_0041"
down_revision = "20261214_0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A Mini CRM instance can have already bootstrapped its additive tables.
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("crm_tax_months"):
        op.create_table(
            "crm_tax_months",
            sa.Column("month", sa.Date(), primary_key=True),
            sa.Column("rate_bps", sa.Integer(), nullable=True),
            sa.Column("updated_by", sa.String(100), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint("rate_bps BETWEEN 0 AND 10000", name="crm_tax_rate_range"),
        )
    if not inspector.has_table("crm_tax_payments"):
        op.create_table(
            "crm_tax_payments",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("month", sa.Date(), nullable=False),
            sa.Column("paid_on", sa.Date(), nullable=False),
            sa.Column("amount_minor", sa.BigInteger(), nullable=False),
            sa.Column("note", sa.String(160), nullable=False),
            sa.Column("reverses_id", sa.String(36), sa.ForeignKey("crm_tax_payments.id"), unique=True),
            sa.Column("created_by", sa.String(100), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint("amount_minor > 0", name="crm_tax_amount_positive"),
            sa.CheckConstraint("reverses_id IS NULL OR reverses_id <> id", name="crm_tax_no_self_reversal"),
        )
        op.create_index("ix_crm_tax_payments_month", "crm_tax_payments", ["month"])


def downgrade() -> None:
    op.drop_table("crm_tax_payments")
    op.drop_table("crm_tax_months")
