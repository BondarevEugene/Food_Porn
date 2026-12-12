"""Track optional hero video separately from book and audio delivery.

Revision ID: 20261212_0040
Revises: 20261211_0039
"""
import sqlalchemy as sa

from alembic import op

revision = "20261212_0040"
down_revision = "20261211_0039"
branch_labels = None
depends_on = None

_TABLE = "little_legend_production_effects"
_CONSTRAINT = "ck_ll_effect_kind"
_PREVIOUS = (
    "kind IN ('writer_ai', 'illustration_ai', 'telegram_pdf', "
    "'telegram_auto_request', 'telegram_gift_audio')"
)


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _PREVIOUS[:-1] + ", 'telegram_hero_video')")


def downgrade() -> None:
    recorded = op.get_bind().execute(sa.text(
        "SELECT 1 FROM little_legend_production_effects WHERE kind = 'telegram_hero_video' LIMIT 1",
    )).first()
    if recorded is not None:
        raise RuntimeError("Cannot downgrade while hero video delivery history exists")
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _PREVIOUS)
