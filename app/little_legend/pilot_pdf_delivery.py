"""One durable Telegram send per pilot edition, independent of PDF bytes."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from app.little_legend.production_effect_ledger import (
    EffectKind,
    EffectStatus,
    ProductionEffect,
    get_effect,
    request_fingerprint,
    reserve_effect,
    transition_effect,
)

log = logging.getLogger(__name__)
PILOT_PDF_EDITION = "editorial-v2"


def pilot_delivery_identity(*, owner_id: int, story_id: int) -> dict:
    fingerprint = request_fingerprint({
        "edition": PILOT_PDF_EDITION, "owner_id": owner_id, "story_id": story_id,
    })
    return {
        "effect_key": f"llpilotpdf:{fingerprint}",
        "owner_id": owner_id,
        "story_id": story_id,
        "kind": EffectKind.TELEGRAM_PDF,
        "request_sha256": fingerprint,
    }


async def get_pilot_delivery(*, owner_id: int, story_id: int) -> ProductionEffect | None:
    return await get_effect(**pilot_delivery_identity(owner_id=owner_id, story_id=story_id))


async def dispatch_pilot_pdf(
    *, owner_id: int, story_id: int, send: Callable[[], Awaitable[int]],
) -> EffectStatus:
    """Fence before calling Telegram. A lost acknowledgement never permits another send."""
    identity = pilot_delivery_identity(owner_id=owner_id, story_id=story_id)
    effect, _ = await reserve_effect(**identity)
    if effect.status != EffectStatus.RESERVED:
        return effect.status
    key = {"effect_key": identity["effect_key"], "owner_id": owner_id, "story_id": story_id}
    try:
        await transition_effect(
            **key, expected_status=EffectStatus.RESERVED, next_status=EffectStatus.DISPATCHED,
        )
    except PermissionError:
        refreshed = await get_effect(**identity)
        return refreshed.status if refreshed else EffectStatus.UNCERTAIN
    try:
        message_id = await send()
        if type(message_id) is not int or message_id <= 0:
            raise ValueError("Invalid Telegram acknowledgement")
    except Exception as exc:
        log.warning("pilot_pdf_send_unconfirmed story_id=%d error=%s", story_id, type(exc).__name__)
        try:
            await transition_effect(
                **key, expected_status=EffectStatus.DISPATCHED, next_status=EffectStatus.UNCERTAIN,
            )
        except Exception as db_exc:
            log.error("pilot_pdf_delivery_projection_failed story_id=%d error=%s",
                      story_id, type(db_exc).__name__)
        return EffectStatus.UNCERTAIN
    try:
        await transition_effect(
            **key, expected_status=EffectStatus.DISPATCHED, next_status=EffectStatus.CONFIRMED,
            provider_reference=str(message_id),
        )
    except Exception as exc:
        log.error("pilot_pdf_delivery_projection_failed story_id=%d error=%s",
                  story_id, type(exc).__name__)
        return EffectStatus.UNCERTAIN
    return EffectStatus.CONFIRMED
