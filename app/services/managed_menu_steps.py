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
EXTENDED_PATH = "/internal/owned-bots/food-porn/menu-steps/v2"
ROUTES_PATH = "/internal/owned-bots/food-porn/menu-steps/v3"
ORDERS = (("mood", "appearance", "dishes"), ("appearance", "mood", "dishes"))
PHOTO_CHAINS = (("cover", "spread", "review"), ("spread", "cover", "review"))
RECEIPT_PATH = ROUTES_PATH + "/receipt"
RECEIPT_DOMAIN = b"MENU-RECEIPT-V1\n"
TTL_SECONDS = 180


@dataclass(frozen=True)
class MenuPlan:
    version: int
    sequence: tuple[str, ...]
    dinner_sequence: tuple[str, ...] | None = None

    def for_meal(self, meal: str) -> MenuPlan:
        if meal == "dinner" and self.dinner_sequence is not None:
            return MenuPlan(self.version, self.dinner_sequence)
        return self

    @property
    def prefers_cuisine(self) -> bool:
        return self.sequence[2] == "cuisine"

    @property
    def entry_stage(self) -> str:
        return f"{self.sequence[0]}_then_{self.sequence[1]}"

    @property
    def photo_first(self) -> str | None:
        return self.sequence[3] if tuple(self.sequence[3:]) in PHOTO_CHAINS else None


_cached: tuple[MenuPlan, float] | None = None


def current_plan() -> MenuPlan | None:
    if _cached is not None and time.monotonic() - _cached[1] <= TTL_SECONDS:
        return _cached[0]
    return None


async def refresh(
    client: httpx.AsyncClient, *, origin: str, key: str, secret: str, telegram_id: int,
    prefer_extended: bool = False, prefer_routes: bool = False,
) -> None:
    # For third-party Fleet origins, keep telemetry only. Never send a read
    # signature or consume instructions from an arbitrary connected registry.
    if origin != ORIGIN or key != "food_porn" or type(telegram_id) is not int or telegram_id < 1:
        return
    global _cached
    now = str(int(time.time()))
    nonce = uuid4().hex
    protocol = 3 if prefer_routes else (2 if prefer_extended else 1)
    path = (PATH, EXTENDED_PATH, ROUTES_PATH)[protocol - 1]
    domain = f"MENU-V{protocol}\n".encode()
    intent = f"GET\n{path}\n{now}\n{nonce}\n{telegram_id}".encode()
    legacy_fallback = False
    try:
        async with client.stream("GET", origin + path, follow_redirects=False, headers={
            "X-Timestamp": now, "X-Nonce": nonce, "X-Bot-Id": str(telegram_id),
            "X-Signature": hmac.new(secret.encode(), intent, hashlib.sha256).hexdigest(),
        }) as answer:
            if answer.status_code == 404:
                if protocol == 1:
                    _cached = None
                    return
                legacy_fallback = True
            else:
                answer.raise_for_status()
                raw = bytearray()
                async for chunk in answer.aiter_bytes(chunk_size=1024):
                    if len(raw) + len(chunk) > 1024:
                        raise ValueError("Plan too large")
                    raw.extend(chunk)
                verified = hmac.digest(secret.encode(), domain + nonce.encode() + b"\n" + raw,
                                       "sha256").hex()
                signature = answer.headers.get("X-Graph-Signature", "")
                if not hmac.compare_digest(signature.encode(), verified.encode()):
                    raise ValueError("Invalid plan signature")
        if legacy_fallback:
            await refresh(
                client, origin=origin, key=key, secret=secret, telegram_id=telegram_id,
                prefer_extended=protocol == 3,
            )
            return
        plan = _decode_plan(json.loads(raw), protocol)
        _cached = (plan, time.monotonic()) if plan.version else None
        if protocol == 3:
            await _report_receipt(client, secret=secret, telegram_id=telegram_id, version=plan.version)
    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
        logger.warning("Menu path refresh unavailable (%s); last verified plan has a short expiry",
                       type(exc).__name__)


async def _report_receipt(client: httpx.AsyncClient, *, secret: str, telegram_id: int, version: int) -> None:
    """Only acknowledge a validated v3 plan, after making it available to new orders."""
    stamp = str(int(time.time()))
    raw = json.dumps({"bot_id": telegram_id, "version": version}, separators=(",", ":")).encode()
    signature = hmac.digest(secret.encode(), RECEIPT_DOMAIN + stamp.encode() + b"\n" + raw,
                            "sha256").hex()
    try:
        response = await client.post(
            ORIGIN + RECEIPT_PATH, content=raw, follow_redirects=False,
            headers={"X-Timestamp": stamp, "X-Signature": signature, "Content-Type": "application/json"},
        )
        # Old portals do not accept receipts yet; this does not invalidate the plan.
        if response.status_code not in (404, 405):
            response.raise_for_status()
    except (httpx.HTTPError, TimeoutError) as exc:
        logger.warning("Menu route receipt not delivered (%s)", type(exc).__name__)


def _decode_plan(payload: object, protocol: int) -> MenuPlan:
    field = "routes" if protocol == 3 else "steps"
    if not isinstance(payload, dict) or set(payload) != {"version", field}:
        raise ValueError("Invalid plan shape")
    version = payload["version"]
    if type(version) is not int or not 0 <= version < 2**31:
        raise ValueError("Invalid plan version")
    native = ORDERS + tuple(prefix + photos for prefix in ORDERS for photos in PHOTO_CHAINS)
    cuisine = tuple(prefix[:2] + ("cuisine",) + photos for prefix in ORDERS for photos in PHOTO_CHAINS)

    def parse(steps: object, allowed: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
        if (not isinstance(steps, list) or tuple(steps) not in allowed
                or (version == 0 and tuple(steps) != ORDERS[0])):
            raise ValueError("Invalid step list")
        return tuple(steps)

    if protocol == 3:
        routes = payload[field]
        if not isinstance(routes, dict) or set(routes) != {"breakfast", "dinner"}:
            raise ValueError("Both meal routes are required")
        return MenuPlan(version, parse(routes["breakfast"], native + cuisine),
                        parse(routes["dinner"], native + cuisine))
    return MenuPlan(version, parse(payload[field], ORDERS if protocol == 1 else native))


STAGES = {
    "mood_then_appearance": ("mood", "appearance_final"),
    "appearance_then_mood": ("appearance", "mood_final"),
    "mood_final": ("mood", None),
    "appearance_final": ("appearance", None),
}


def start_stage() -> str | None:
    plan = current_plan()
    if plan is not None:
        return plan.entry_stage
    return None


def transition(value: str | None) -> tuple[str | None, str | None]:
    return STAGES.get(value, (None, None))
