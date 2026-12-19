"""Consume the signed storefront order; runtime always owns visibility and callbacks."""

from __future__ import annotations

import hmac
import json
import logging
import time
from uuid import uuid4

import httpx

from app.services.managed_menu_steps import ORIGIN, TTL_SECONDS

logger = logging.getLogger(__name__)
PATH = "/internal/owned-bots/food-porn/storefront/v1"
DOMAIN = b"STOREFRONT-V1\n"
RECEIPT = b"STOREFRONT-RECEIPT-V1\n"
DEFAULT = ("home_menu", "home_examples", "home_gift", "home_book")
BUTTONS = dict(zip(DEFAULT, ("prod_food_porn", "home_examples", "prod_manifestation", "prod_little_legend"), strict=True))
_cached: tuple[tuple[str, ...], float] | None = None


def apply_order(rows):
    plan = _cached
    if plan is None or not 0 <= time.monotonic() - plan[1] < TTL_SECONDS:
        return rows
    rank = {BUTTONS[key]: ix for ix, key in enumerate(plan[0])}
    # Only reorder visible rows already admitted by the bot's access rules.
    # Orders, prices, help and Admin are not in the allowlist.
    indices = [i for i, row in enumerate(rows) if len(row) == 1 and row[0].callback_data in rank]
    visible = sorted((rows[i] for i in indices), key=lambda row: rank[row[0].callback_data])
    result = list(rows)
    for i, row in zip(indices, visible, strict=True):
        result[i] = row
    return result


def decode(raw: bytes) -> tuple[int, tuple[str, ...]]:
    obj = json.loads(raw)
    if not isinstance(obj, dict) or set(obj) != {"version", "order"}:
        raise ValueError("Invalid storefront object")
    version, keys = obj["version"], obj["order"]
    if (type(version) is not int or not 0 <= version < 2**31 or not isinstance(keys, list)
            or len(keys) != len(DEFAULT) or any(not isinstance(key, str) for key in keys)
            or set(keys) != set(DEFAULT) or not version and tuple(keys) != DEFAULT):
        raise ValueError("Invalid storefront order")
    return version, tuple(keys)


async def refresh(client: httpx.AsyncClient, *, origin: str, key: str, secret: str, telegram_id: int) -> None:
    if origin != ORIGIN or key != "food_porn" or type(telegram_id) is not int or telegram_id <= 0:
        return
    global _cached
    stamp, nonce = str(int(time.time())), uuid4().hex
    request = f"GET\n{PATH}\n{stamp}\n{nonce}\n{telegram_id}".encode()
    try:
        async with client.stream("GET", origin + PATH, follow_redirects=False, headers={
            "X-Timestamp": stamp, "X-Nonce": nonce, "X-Bot-Id": str(telegram_id),
            "X-Signature": hmac.digest(secret.encode(), request, "sha256").hex(),
        }) as response:
            if response.status_code == 404:
                _cached = None
                return
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=1024):
                if len(raw) + len(chunk) > 1024:
                    raise ValueError("Storefront response too large")
                raw.extend(chunk)
            signature = hmac.digest(secret.encode(), DOMAIN + nonce.encode() + b"\n" + raw, "sha256").hex()
            if not hmac.compare_digest(signature.encode(), response.headers.get("X-Graph-Signature", "").encode()):
                raise ValueError("Storefront signature invalid")
        version, order = decode(bytes(raw))
        _cached = (order, time.monotonic()) if version else None
        stamp = str(int(time.time()))
        payload = json.dumps({"bot_id": telegram_id, "version": version}, separators=(",", ":")).encode()
        result = await client.post(origin + PATH + "/receipt", follow_redirects=False, content=payload, headers={
            "X-Timestamp": stamp, "Content-Type": "application/json",
            "X-Signature": hmac.digest(secret.encode(), RECEIPT + stamp.encode() + b"\n" + payload, "sha256").hex(),
        })
        if result.status_code not in (404, 405):
            result.raise_for_status()
    except (httpx.HTTPError, TimeoutError, ValueError, UnicodeError, RecursionError) as exc:
        logger.warning("Storefront refresh not confirmed (%s); verified order expires automatically", type(exc).__name__)
