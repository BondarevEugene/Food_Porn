"""Add Instagram ad mapping and Telegram menu funnel attribution."""

import sqlalchemy as sa

from alembic import op

revision = "20261214_0040"
down_revision = "20261214_0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("crm_ad_drafts", sa.Column("meta_ad_id", sa.String(30)))
    op.create_index("ix_crm_ad_drafts_meta_ad_id", "crm_ad_drafts", ["meta_ad_id"], unique=True)
    op.add_column("crm_ad_starts", sa.Column("lookup_hash", sa.String(64)))
    op.add_column("crm_ad_starts", sa.Column("last_started_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_crm_ad_starts_lookup", "crm_ad_starts", ["lookup_hash", "last_started_at"]
    )
    op.create_table(
        "crm_ad_menu_attributions",
        sa.Column("menu_id", sa.Integer(), sa.ForeignKey("menus.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("code", sa.String(24), sa.ForeignKey("crm_ad_drafts.code", ondelete="CASCADE"), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_crm_ad_menu_attributions_code", "crm_ad_menu_attributions", ["code"])


def downgrade() -> None:
    op.drop_index("ix_crm_ad_menu_attributions_code", table_name="crm_ad_menu_attributions")
    op.drop_table("crm_ad_menu_attributions")
    op.drop_index("ix_crm_ad_starts_lookup", table_name="crm_ad_starts")
    op.drop_column("crm_ad_starts", "last_started_at")
    op.drop_column("crm_ad_starts", "lookup_hash")
    op.drop_index("ix_crm_ad_drafts_meta_ad_id", table_name="crm_ad_drafts")
    op.drop_column("crm_ad_drafts", "meta_ad_id")
