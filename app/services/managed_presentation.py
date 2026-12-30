"""Signed, expiring Food_Porn content override; all callbacks remain local."""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from html import escape
from uuid import uuid4

import httpx

from app.services.bot_control_contract import (
    DOMAIN,
    MAX_PAYLOAD,
    PATH,
    PROVIDERS,
    RECEIPT,
    decode_release,
    encode,
    validate_inventory,
)
from app.services.button_icons import HOME_ICONS, with_icon
from app.services.managed_menu_steps import ORIGIN, TTL_SECONDS

logger = logging.getLogger(__name__)
_cached: tuple[dict, float] | None = None
HOME_FIELDS = {
    "prod_food_porn": "home_menu", "home_examples": "home_examples",
    "prod_manifestation": "home_gift", "prod_little_legend": "home_book",
}


def current():
    if _cached is not None and 0 <= time.monotonic() - _cached[1] < TTL_SECONDS:
        return _cached[0]
    return None


def normalized(lang):
    lang = str(lang).lower()
    return {"ukrainian": "uk", "russian": "ru", "english": "en"}.get(lang, lang)


def label(lang, field):
    data = current()
    if data is None:
        return ""
    return data["locales"].get(normalized(lang), {}).get(field, "")


def flag(field, *, default=False):
    data = current()
    return data[field] if data else default


def apply_home_labels(rows, lang):
    result = []
    for row in rows:
        buttons = []
        for button in row:
            field = HOME_FIELDS.get(button.callback_data)
            override = label(lang, field) if field else ""
            if override:
                # Retain the marker already applied by the local access policy.
                suffix = " · 🧪 TEST" if " · 🧪 TEST" in button.text else ""
                button = button.model_copy(update={"text": with_icon(override, HOME_ICONS[button.callback_data]) + suffix})
            buttons.append(button)
        result.append(buttons)
    return result


def home_copy(lang, built_in):
    if current() is None:
        return built_in
    headline, _, intro = built_in.partition("\n\n")
    custom_headline = label(lang, "home_headline")
    if custom_headline:
        headline = escape(custom_headline)
    else:
        headline = headline.removeprefix("<b>").removesuffix("</b>")
    if flag("bold_headline", default=True):
        headline = f"<b>{headline}</b>"
    custom_intro = label(lang, "home_intro")
    return headline + "\n\n" + (escape(custom_intro) if custom_intro else intro)


def payment_inventory(settings):
    """A local configuration observation, never a provider request or a payment check."""
    from app.services.payment import PaymentService
    from app.services.wayforpay import WayForPayService

    cards = PaymentService(settings)
    way = WayForPayService(settings)
    return {
        "wayforpay": ("test" if settings.wayforpay_test_mode else "configured") if way.ready else "missing",
        "mono": "configured" if cards.mono_ready else "missing",
        "portmone": "configured" if cards.portmone_ready else "missing",
        "stars": "local",
    }


async def refresh(client: httpx.AsyncClient, *, origin: str, key: str, secret: str, telegram_id: int,
                  inventory: dict | None = None) -> None:
    # Never use a third-party fleet origin as an authority over local settings.
    if origin != ORIGIN or key != "food_porn" or type(telegram_id) is not int or not 0 < telegram_id < 2**52:
        return
    global _cached
    stamp, nonce = str(int(time.time())), uuid4().hex
    intent = f"GET\n{PATH}\n{stamp}\n{nonce}\n{telegram_id}".encode()
    try:
        async with client.stream("GET", origin + PATH, follow_redirects=False, headers={
            "X-Timestamp": stamp, "X-Nonce": nonce, "X-Bot-Id": str(telegram_id),
            "X-Signature": hmac.digest(secret.encode(), intent, "sha256").hex(),
        }) as response:
            # Older deployed portal: keep local originals, let any prior package expire.
            if response.status_code in (404, 405):
                return
            response.raise_for_status()
            raw = bytearray()
            async for part in response.aiter_bytes(chunk_size=1024):
                if len(raw) + len(part) > MAX_PAYLOAD:
                    raise ValueError("Presentation package too large")
                raw.extend(part)
            expected = hmac.digest(secret.encode(), DOMAIN + nonce.encode() + b"\n" + raw,
                                   "sha256").hex()
            if not hmac.compare_digest(expected.encode(), response.headers.get(
                    "X-Presentation-Signature", "").encode()):
                raise ValueError("Invalid presentation signature")
        version, content = decode_release(bytes(raw))
        _cached = (content, time.monotonic()) if version else None
        stamp = str(int(time.time()))
        receipt = encode({"bot_id": telegram_id, "nonce": nonce, "version": version,
                          "digest": hashlib.sha256(raw).hexdigest(),
                          "inventory": validate_inventory(inventory or dict.fromkeys(PROVIDERS, "unknown"))})
        reply = await client.post(origin + PATH + "/receipt", content=receipt, follow_redirects=False, headers={
            "Content-Type": "application/json", "X-Timestamp": stamp,
            "X-Signature": hmac.digest(secret.encode(), RECEIPT + stamp.encode() + b"\n" + receipt,
                                       "sha256").hex(),
        })
        reply.raise_for_status()
        if reply.status_code != 204:
            raise ValueError("Presentation receipt not acknowledged")
    except (httpx.HTTPError, TimeoutError, ValueError, UnicodeError, RecursionError) as exc:
        logger.warning("Presentation sync not confirmed (%s); local defaults remain available", type(exc).__name__)
