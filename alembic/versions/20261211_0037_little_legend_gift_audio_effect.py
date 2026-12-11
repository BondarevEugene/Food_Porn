"""Track gift audio delivery independently from PDF.

Revision ID: 20261211_0037
Revises: 20261211_0036
"""
import sqlalchemy as sa

from alembic import op

revision = "20261211_0037"
down_revision = "20261211_0036"
branch_labels = None
depends_on = None

_TABLE = "little_legend_production_effects"
_PREVIOUS = "kind IN ('writer_ai', 'illustration_ai', 'telegram_pdf', 'telegram_auto_request')"


def upgrade() -> None:
    op.add_column(
        'little_legend_fulfillment_jobs', sa.Column('gift_audio_source_sha256', sa.String(64), nullable=True),
    )
    op.drop_constraint("ck_ll_effect_kind", _TABLE, type_="check")
    op.create_check_constraint(
        "ck_ll_effect_kind", _TABLE, _PREVIOUS[:-1] + ", 'telegram_gift_audio')",
    )


def downgrade() -> None:
    recorded = op.get_bind().execute(sa.text(
        "SELECT 1 FROM little_legend_production_effects WHERE kind = 'telegram_gift_audio' LIMIT 1",
    )).first()
    if recorded is not None:
        raise RuntimeError("Cannot downgrade while gift audio delivery history exists")
    op.drop_constraint("ck_ll_effect_kind", _TABLE, type_="check")
    op.create_check_constraint("ck_ll_effect_kind", _TABLE, _PREVIOUS)
    op.drop_column('little_legend_fulfillment_jobs', 'gift_audio_source_sha256')
