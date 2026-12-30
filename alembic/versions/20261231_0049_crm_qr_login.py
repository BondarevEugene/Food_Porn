"""Add revocable browser credentials and one-use QR challenges."""

from alembic import op
from app.crm.models import CRMQRChallenge, CRMTrustedSession

revision = "20261231_0049"
down_revision = "20261230_0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    CRMQRChallenge.__table__.create(connection, checkfirst=True)
    CRMTrustedSession.__table__.create(connection, checkfirst=True)


def downgrade() -> None:
    connection = op.get_bind()
    CRMTrustedSession.__table__.drop(connection, checkfirst=True)
    CRMQRChallenge.__table__.drop(connection, checkfirst=True)
