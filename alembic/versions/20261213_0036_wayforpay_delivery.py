"""Track queued and completed WayForPay file delivery."""

import sqlalchemy as sa

from alembic import op

revision = "20261213_0036"
down_revision = "20261213_0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("wayforpay_payments", sa.Column("delivery_due_at", sa.DateTime(timezone=True)))
    op.add_column("wayforpay_payments", sa.Column("delivery_sent_at", sa.DateTime(timezone=True)))
    op.create_index("ix_wayforpay_payments_delivery_due_at", "wayforpay_payments", ["delivery_due_at"])


def downgrade() -> None:
    op.drop_index("ix_wayforpay_payments_delivery_due_at", table_name="wayforpay_payments")
    op.drop_column("wayforpay_payments", "delivery_sent_at")
    op.drop_column("wayforpay_payments", "delivery_due_at")
