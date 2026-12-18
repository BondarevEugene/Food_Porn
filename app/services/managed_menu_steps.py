"""Food_Porn's allowlisted adapter for OmniFactory's menu-step release."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from uuid import uuid4

import httpx

logger = logging.getLogger(__name__)
ORIGIN = "https://omnifactory.up.railway.app"
PATH = "/internal/owned-bots/food-porn/menu-steps/v1"
ORDERS = (("mood", "appearance", "dishes"), ("appearance", "mood", "dishes"))
TTL_SECONDS = 180


@dataclass(frozen=True)
class MenuPlan:
    version: int
    sequence: tuple[str, ...]


_cached: tuple[MenuPlan, float] | None = None


def current_plan() -> MenuPlan | None:
    if _cached is not None and time.monotonic() - _cached[1] <= TTL_SECONDS:
        return _cached[0]
    return None


async def refresh(
    client: httpx.AsyncClient, *, origin: str, key: str, secret: str, telegram_id: int,
) -> None:
    # For third-party Fleet origins, keep telemetry only. Never send a read
    # signature or consume instructions from an arbitrary connected registry.
    if origin != ORIGIN or key != "food_porn" or type(telegram_id) is not int or telegram_id < 1:
        return
    global _cached
    now = str(int(time.time()))
    nonce = uuid4().hex
    intent = f"GET\n{PATH}\n{now}\n{nonce}\n{telegram_id}".encode()
    try:
        async with client.stream("GET", origin + PATH, follow_redirects=False, headers={
            "X-Timestamp": now, "X-Nonce": nonce, "X-Bot-Id": str(telegram_id),
            "X-Signature": hmac.new(secret.encode(), intent, hashlib.sha256).hexdigest(),
        }) as answer:
            if answer.status_code == 404:
                _cached = None
                return
            answer.raise_for_status()
            raw = bytearray()
            async for chunk in answer.aiter_bytes(chunk_size=1024):
                if len(raw) + len(chunk) > 1024:
                    raise ValueError("Plan too large")
                raw.extend(chunk)
            verified = hmac.digest(secret.encode(), b"MENU-V1\n" + nonce.encode() + b"\n" + raw,
                                   "sha256").hex()
            signature = answer.headers.get("X-Graph-Signature", "")
            if not hmac.compare_digest(signature.encode(), verified.encode()):
                raise ValueError("Invalid plan signature")
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != {"version", "steps"}:
            raise ValueError("Invalid plan shape")
        version, steps = payload["version"], payload["steps"]
        if (type(version) is not int or not 0 <= version < 2**31 or not isinstance(steps, list)
                or tuple(steps) not in ORDERS or (version == 0 and tuple(steps) != ORDERS[0])):
            raise ValueError("Invalid plan version or step list")
        _cached = (MenuPlan(version, tuple(steps)), time.monotonic()) if version else None
    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
        logger.warning("Menu path refresh unavailable (%s); last verified plan has a short expiry",
                       type(exc).__name__)


STAGES = {
    "mood_then_appearance": ("mood", "appearance_final"),
    "appearance_then_mood": ("appearance", "mood_final"),
    "mood_final": ("mood", None),
    "appearance_final": ("appearance", None),
}


def start_stage() -> str | None:
    plan = current_plan()
    if plan is not None:
        return f"{plan.sequence[0]}_then_{plan.sequence[1]}"
    return None


def transition(value: str | None) -> tuple[str | None, str | None]:
    return STAGES.get(value, (None, None))
