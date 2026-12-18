"""Pin a new menu's managed onboarding stage across restarts."""
import sqlalchemy as sa

from alembic import op

revision = "20261218_0045"
down_revision = "20261218_0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("menus", sa.Column("managed_menu_step", sa.String(40), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("menus") as batch:
        batch.drop_column("managed_menu_step")
