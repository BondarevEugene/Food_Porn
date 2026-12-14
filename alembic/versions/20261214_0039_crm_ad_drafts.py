"""Keep ad plans and privacy-scoped Telegram start counters."""

import sqlalchemy as sa

from alembic import op

revision = "20261214_0039"
down_revision = "20261214_0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crm_ad_drafts",
        sa.Column("code", sa.String(24), primary_key=True),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("product", sa.String(24), nullable=False),
        sa.Column("channel", sa.String(24), nullable=False),
        sa.Column("audience", sa.String(160), nullable=False),
        sa.Column("budget_uah", sa.Numeric(12, 2), nullable=True),
        sa.Column("note", sa.String(800), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_crm_ad_drafts_created_at", "crm_ad_drafts", ["created_at"])
    op.create_table(
        "crm_ad_starts",
        sa.Column("code", sa.String(24), sa.ForeignKey("crm_ad_drafts.code", ondelete="CASCADE"), primary_key=True),
        sa.Column("visitor_hash", sa.String(64), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("crm_ad_starts")
    op.drop_index("ix_crm_ad_drafts_created_at", table_name="crm_ad_drafts")
    op.drop_table("crm_ad_drafts")
