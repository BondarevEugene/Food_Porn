"""Store an append-only Little Legend refund reconciliation journal."""
import sqlalchemy as sa

from alembic import op

revision = "20261211_0035"
down_revision = "20261122_0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "little_legend_refund_journal",
        sa.Column("payment_id", sa.Integer(), sa.ForeignKey("wayforpay_payments.id"), primary_key=True),
        sa.Column("cumulative_minor", sa.BigInteger(), primary_key=True),
        sa.Column("increment_minor", sa.BigInteger(), nullable=False),
        sa.Column("recorded_by", sa.String(100), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "increment_minor > 0 AND cumulative_minor >= increment_minor",
            name="ck_ll_refund_journal_amounts",
        ),
    )


def downgrade() -> None:
    existing = op.get_bind().execute(sa.text(
        "SELECT 1 FROM little_legend_refund_journal LIMIT 1"
    )).first()
    if existing is not None:
        raise RuntimeError("Cannot remove non-empty Little Legend refund journal")
    op.drop_table("little_legend_refund_journal")
