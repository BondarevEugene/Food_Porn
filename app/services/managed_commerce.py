"""Pull and acknowledge an explicitly enabled commerce policy; fail closed on stale policy."""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from decimal import Decimal
from uuid import uuid4

import httpx

from app.services import bot_commerce_contract as contract
from app.services.managed_menu_steps import ORIGIN, TTL_SECONDS

logger = logging.getLogger(__name__)
_cached: tuple[dict, float] | None = None


class PolicyUnavailable(ValueError):
    """A new managed checkout cannot be issued."""


def inventory(settings):
    from app.services.wayforpay import WayForPayService

    service = WayForPayService(settings)
    status = "test" if service.ready and settings.wayforpay_test_mode else (
        "configured" if service.ready else "missing"
    )
    default = f"{service.price_for('menu'):.2f}"
    return contract.validate_inventory({
        "opted_in": bool(settings.omni_managed_commerce_enabled),
        "gateway": status,
        "default_uah": default,
    })


def menu_policy(settings):
    if not getattr(settings, "omni_managed_commerce_enabled", False) or settings.wayforpay_test_mode:
        return None
    if _cached is None or not 0 <= time.monotonic() - _cached[1] < TTL_SECONDS:
        return {"mode": "unavailable", "price_uah": None}
    return dict(_cached[0]["menu_wayforpay"])


def menu_amount(settings, fallback):
    """Only call for a new live entitlement-bearing WayForPay menu invoice."""
    policy = menu_policy(settings)
    if policy is None:
        return fallback
    if policy["mode"] == "unavailable":
        raise PolicyUnavailable("Managed menu policy temporarily unavailable")
    if policy["mode"] == "pause":
        raise PolicyUnavailable("New menu card invoices temporarily paused")
    if policy["mode"] == "override":
        return Decimal(policy["price_uah"])
    return fallback


async def refresh(client, *, origin, key, secret, telegram_id, presence=None):
    if origin != ORIGIN or key != "food_porn" or type(telegram_id) is not int or not 0 < telegram_id < 2**52:
        return
    global _cached
    stamp, nonce = str(int(time.time())), uuid4().hex
    intent = f"GET\n{contract.PATH}\n{stamp}\n{nonce}\n{telegram_id}".encode()
    try:
        async with client.stream("GET", origin + contract.PATH, follow_redirects=False, headers={
            "X-Timestamp": stamp, "X-Nonce": nonce, "X-Bot-Id": str(telegram_id),
            "X-Signature": hmac.digest(secret.encode(), intent, "sha256").hex(),
        }) as response:
            if response.status_code in (404, 405):
                return
            response.raise_for_status()
            raw = bytearray()
            async for part in response.aiter_bytes(chunk_size=1024):
                if len(raw) + len(part) > contract.MAX_PAYLOAD:
                    raise ValueError("Commerce release too large")
                raw.extend(part)
            expected = hmac.digest(secret.encode(), contract.DOMAIN + nonce.encode() + b"\n" + raw,
                                   "sha256").hex()
            if not hmac.compare_digest(expected, response.headers.get(contract.SIGNATURE_HEADER, "")):
                raise ValueError("Invalid commerce signature")
        version, content = contract.decode_release(bytes(raw))
        stamp = str(int(time.time()))
        receipt = contract.encode({
            "bot_id": telegram_id, "nonce": nonce, "version": version,
            "digest": hashlib.sha256(raw).hexdigest(),
            "inventory": contract.validate_inventory(presence or contract.empty_inventory()),
        })
        reply = await client.post(origin + contract.PATH + "/receipt", content=receipt,
                                  follow_redirects=False, headers={
            "Content-Type": "application/json", "X-Timestamp": stamp,
            "X-Signature": hmac.digest(secret.encode(), contract.RECEIPT + stamp.encode() + b"\n" + receipt,
                                       "sha256").hex(),
        })
        reply.raise_for_status()
        if reply.status_code != 204:
            raise ValueError("Commerce receipt not accepted")
        _cached = (content, time.monotonic())
    except (httpx.HTTPError, TimeoutError, ValueError, UnicodeError, RecursionError):
        logger.warning("Commerce sync not confirmed; existing invoices unaffected")
