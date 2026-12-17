"""Link new gift checkouts to the campaign chosen before payment."""

import sqlalchemy as sa

from alembic import op

revision = "20261217_0043"
down_revision = "20261217_0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    schema = sa.inspect(op.get_bind())
    if "last_gift_clicked_at" not in {column["name"] for column in schema.get_columns("crm_ad_starts")}:
        op.add_column("crm_ad_starts", sa.Column("last_gift_clicked_at", sa.DateTime(timezone=True), nullable=True))
    for table, key, key_type in (
        ("crm_ad_gift_attributions", "purchase_id", sa.String(36)),
        ("crm_ad_collage_attributions", "order_id", sa.Integer()),
    ):
        if not schema.has_table(table):
            op.create_table(
                table, sa.Column(key, key_type, primary_key=True),
                sa.Column("code", sa.String(24), sa.ForeignKey("crm_ad_drafts.code", ondelete="CASCADE"), nullable=False),
            )
            op.create_index(f"ix_{table}_code", table, ["code"])


def downgrade() -> None:
    for table in ("crm_ad_collage_attributions", "crm_ad_gift_attributions"):
        op.drop_index(f"ix_{table}_code", table_name=table)
        op.drop_table(table)
    op.drop_column("crm_ad_starts", "last_gift_clicked_at")
