"""Add the first create-button press to each existing campaign visitor."""

import sqlalchemy as sa

from alembic import op

revision = "20261217_0042"
down_revision = "20261217_0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("crm_ad_starts", sa.Column("clicked_create_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("crm_ad_starts", "clicked_create_at")
