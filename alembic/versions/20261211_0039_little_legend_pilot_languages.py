"""Store the explicit Telegram language of a pilot book customer.

Revision ID: 20261211_0039
Revises: 20261211_0038
"""
import sqlalchemy as sa

from alembic import op

revision = "20261211_0039"
down_revision = "20261211_0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "little_legend_pilot_languages",
        sa.Column("owner_id", sa.BigInteger(), primary_key=True),
        sa.Column("language", sa.String(2), nullable=False),
        sa.CheckConstraint("language IN ('ru', 'uk', 'en')", name="ck_ll_pilot_language"),
    )


def downgrade() -> None:
    op.drop_table("little_legend_pilot_languages")
