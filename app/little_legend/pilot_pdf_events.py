"""Store only the categorical outcome of a pilot PDF attempt."""
from __future__ import annotations

import asyncio
import logging
from typing import Literal

from app.crm.models import Audit
from app.database.session import async_session_maker

ACTOR = "system:little-legend-pdf"
PdfOutcome = Literal["not_ready", "pdf_error", "delivery_unconfirmed", "sent"]
log = logging.getLogger(__name__)


def audit_action(story_id: int) -> str:
    return f"little_legend_pdf:{story_id}"


async def _save(story_id: int, outcome: PdfOutcome) -> None:
    async with async_session_maker() as session:
        session.add(Audit(actor=ACTOR, action=audit_action(story_id), details={"outcome": outcome}))
        await session.commit()


async def record_pdf_outcome(story_id: int, outcome: PdfOutcome) -> None:
    try:
        await asyncio.wait_for(_save(story_id, outcome), timeout=2)
    except Exception as exc:
        # Instrumentation must never cause an extra Telegram send or mask its outcome.
        log.warning("pilot_pdf_telemetry_failed story_id=%d error=%s", story_id, type(exc).__name__)
