"""Persist the current Little Legend pilot Telegram form.

Revision ID: 20261211_0038
Revises: 20261211_0037
"""
import sqlalchemy as sa

from alembic import op

revision = "20261211_0038"
down_revision = "20261211_0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "little_legend_pilot_intakes",
        sa.Column("owner_id", sa.BigInteger(), primary_key=True),
        sa.Column("flow_key", sa.String(20), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM little_legend_pilot_intakes LIMIT 1")).first():
        raise RuntimeError("Cannot discard unfinished Telegram drafts")
    op.drop_table("little_legend_pilot_intakes")
