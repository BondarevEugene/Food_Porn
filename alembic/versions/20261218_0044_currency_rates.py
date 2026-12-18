"""Create exchange-rate storage on databases installed only via Alembic."""

import sqlalchemy as sa

from alembic import op

revision = "20261218_0044"
down_revision = "20261217_0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # An older bootstrap could already have created and populated this table.
    if sa.inspect(op.get_bind()).has_table("currency_rates"):
        return
    op.create_table(
        "currency_rates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("date", sa.String(10), nullable=False),
        sa.Column("currency_from", sa.String(10), nullable=False, server_default="USD"),
        sa.Column("currency_to", sa.String(10), nullable=False, server_default="UAH"),
        sa.Column("rate", sa.Numeric(10, 4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_currency_rates_date", "currency_rates", ["date"], unique=True)


def downgrade() -> None:
    # Earlier releases also read this table. It may contain rates from before
    # this revision, so moving the Alembic marker back must not delete it.
    pass
