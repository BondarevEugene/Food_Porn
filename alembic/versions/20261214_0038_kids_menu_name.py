"""Store an optional first name or nickname on the kids' menu."""

import sqlalchemy as sa

from alembic import op

revision = "20261214_0038"
down_revision = "20261214_0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("menus", sa.Column("kids_display_name", sa.String(30), nullable=True))


def downgrade() -> None:
    op.drop_column("menus", "kids_display_name")
