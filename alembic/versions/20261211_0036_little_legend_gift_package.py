"""Freeze the gift surcharge and private dedication in the digital quote."""

import sqlalchemy as sa

from alembic import op

revision = "20261211_0036"
down_revision = "20261211_0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("little_legend_order_quotes", sa.Column(
        "package", sa.String(16), server_default="standard", nullable=False,
    ))
    op.add_column("little_legend_order_quotes", sa.Column(
        "gift_surcharge_minor", sa.BigInteger(), server_default="0", nullable=False,
    ))
    op.add_column("little_legend_order_quotes", sa.Column(
        "dedication", sa.String(280), nullable=True,
    ))
    op.create_check_constraint(
        "ck_ll_quote_package",
        "little_legend_order_quotes",
        "(package = 'standard' AND gift_surcharge_minor = 0 AND dedication IS NULL) OR "
        "(package = 'gift' AND edition = 'digital' AND gift_surcharge_minor > 0 "
        "AND price_minor > gift_surcharge_minor AND dedication IS NOT NULL "
        "AND length(trim(dedication)) BETWEEN 1 AND 280)",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM little_legend_order_quotes WHERE package = 'gift')"
    )).scalar_one():
        raise RuntimeError("Cannot discard a recorded Little Legend gift package")
    op.drop_constraint("ck_ll_quote_package", "little_legend_order_quotes")
    for field in ("dedication", "gift_surcharge_minor", "package"):
        op.drop_column("little_legend_order_quotes", field)
