"""Record consent for specific menu portrait references.

Revision ID: 20261213_0035
Revises: 20261122_0034
"""

import sqlalchemy as sa

from alembic import op

revision = "20261213_0035"
down_revision = "20261122_0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("menus", sa.Column("portrait_ai_consent", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("menus", "portrait_ai_consent")
