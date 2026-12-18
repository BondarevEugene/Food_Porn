"""Pin the published photo order on new menu drafts."""

import sqlalchemy as sa

from alembic import op

revision = "20261218_0046"
down_revision = "20261218_0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("menus", sa.Column("managed_photo_first", sa.String(8), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("menus") as batch:
        batch.drop_column("managed_photo_first")
