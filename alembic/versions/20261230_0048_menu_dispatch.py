"""Persist explicitly approved menu dispatches, without replaying old jobs."""

import sqlalchemy as sa

from alembic import op

revision = "20261230_0048"
down_revision = "20261218_0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("menus", sa.Column("dispatch_pending", sa.Boolean(),
                                     nullable=False, server_default=sa.false()))
    op.create_index("ix_menus_pending_dispatch", "menus", ["id"],
                    postgresql_where=sa.text("dispatch_pending AND status = 'queued'"))


def downgrade() -> None:
    op.drop_index("ix_menus_pending_dispatch", table_name="menus")
    op.drop_column("menus", "dispatch_pending")
