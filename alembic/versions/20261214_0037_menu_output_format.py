"""Store the chosen format of the customer menu PDF."""

import sqlalchemy as sa

from alembic import op

revision = "20261214_0037"
down_revision = "20261213_0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("menus", sa.Column("output_format", sa.String(12), nullable=True))


def downgrade() -> None:
    op.drop_column("menus", "output_format")
