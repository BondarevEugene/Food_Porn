"""Keep paused Telegram drafts separate from the active creation flow.

Revision ID: 20261212_0041
Revises: 20261212_0040
"""
import sqlalchemy as sa

from alembic import op

revision = "20261212_0041"
down_revision = "20261212_0040"
branch_labels = None
depends_on = None

_TABLE = "little_legend_pilot_saved_intakes"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("owner_id", sa.BigInteger(), primary_key=True),
        sa.Column("flow_key", sa.String(20), primary_key=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {_TABLE} LIMIT 1")).first():
        raise RuntimeError("Cannot discard paused Telegram drafts")
    op.drop_table(_TABLE)
