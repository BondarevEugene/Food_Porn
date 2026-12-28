"""Safe, expiring overrides for the existing channel welcome-and-link adapter."""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.services.bot_channels_contract import (
    CHANNELS,
    DEFAULT_CTA,
    DOMAIN,
    LANGUAGES,
    MAX_PAYLOAD,
    PATH,
    RECEIPT,
    SIGNATURE_HEADER,
    decode_release,
    empty_inventory,
    encode,
    validate_inventory,
)
from app.services.managed_menu_steps import ORIGIN, TTL_SECONDS

logger = logging.getLogger(__name__)
_cached: tuple[dict, float] | None = None
# Process-local, aggregate last processing result. No event ID, identity, text or destination.
_activity: dict[str, tuple[str, int]] = {}


def current():
    data = _cached
    if data is not None and 0 <= time.monotonic() - data[1] < TTL_SECONDS:
        return data[0]
    return None


def observe(channel, state):
    if channel in CHANNELS and state in ("accepted", "handled", "error"):
        _activity[channel] = state, int(time.time()) // 60 * 60


def _present(value):
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    return isinstance(value, str) and value.strip().lower() not in {"", "replace_me", "placeholder", "changeme"}


def _https(value):
    try:
        parsed = urlsplit(value)
        return bool(parsed.scheme == "https" and parsed.hostname and not parsed.username
                    and not parsed.password and parsed.port in (443, None))
    except (TypeError, ValueError):
        return False


def readiness(settings):
    """Local presence only. Do not query providers, inspect account details or expose credentials."""
    def present(name):
        return _present(getattr(settings, name, None))

    shared_link = _https(getattr(settings, "miniapp_url", "")) and present("channel_link_secret")
    version = getattr(settings, "meta_graph_api_version", "")
    meta = {
        "meta_verify": present("meta_verify_token"),
        "meta_signature": present("meta_app_secret"),
        "meta_version": isinstance(version, str) and bool(re.fullmatch(r"v[0-9]+\.[0-9]+", version)),
        "signed_link": shared_link,
    }
    public_key = getattr(settings, "discord_public_key", "")
    return {
        "whatsapp": {**meta, "delivery_token": present("whatsapp_access_token"),
                     "destination": present("whatsapp_phone_number_id")},
        # Messenger's existing runtime supports /me when page ID isn't supplied.
        "messenger": {**meta, "delivery_token": present("messenger_page_access_token")},
        "instagram": {**meta, "delivery_token": present("instagram_access_token"),
                      "destination": present("instagram_business_account_id")},
        "viber": {"shared_token": present("viber_auth_token"), "sender_name": present("viber_bot_name"),
                  "signed_link": shared_link},
        "slack": {"signing_secret": present("slack_signing_secret"), "delivery_token": present("slack_bot_token"),
                  "signed_link": shared_link},
        "discord": {"interaction_key": isinstance(public_key, str) and bool(re.fullmatch(r"[0-9a-fA-F]{64}", public_key)),
                    "signed_link": shared_link},
    }


def inventory(presence):
    result = empty_inventory()
    for channel, item in result.items():
        if presence is not None:
            item["checks"] = presence[channel]
        if channel in _activity:
            state, at = _activity[channel]
            item["activity"] = {"state": state, "at": at}
    return validate_inventory(result)


def language_for(event, content):
    if content is None or event.channel not in CHANNELS:
        return None
    hint = getattr(event, "locale_hint", None)
    if not hint and getattr(event, "locale_supplied", True):
        hint = event.language
    if isinstance(hint, str):
        lang = hint.lower()[:2]
        if lang in LANGUAGES:
            return lang
    return content["channels"][event.channel]["fallback"]


def render_welcome(event, language, link, content):
    locale = content["channels"][event.channel]["locales"][language]
    welcome, cta = locale["welcome"], locale["cta"] or DEFAULT_CTA[language]
    prefix = f"{welcome}\n\n" if welcome else ""
    return f"{prefix}{cta}: {link}"


def whatsapp_preview_url(content=None):
    return not (content and content["suppress_whatsapp_preview"])


async def refresh(client: httpx.AsyncClient, *, origin: str, key: str, secret: str,
                  telegram_id: int, presence: dict | None = None) -> None:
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
            if response.status_code in (404, 405):
                return
            response.raise_for_status()
            raw = bytearray()
            async for part in response.aiter_bytes(chunk_size=1024):
                if len(raw) + len(part) > MAX_PAYLOAD:
                    raise ValueError("Channel package too large")
                raw.extend(part)
            expected = hmac.digest(secret.encode(), DOMAIN + nonce.encode() + b"\n" + raw, "sha256").hex()
            if not hmac.compare_digest(expected.encode(), response.headers.get(SIGNATURE_HEADER, "").encode()):
                raise ValueError("Invalid channel signature")
        version, content = decode_release(bytes(raw))
        _cached = (content, time.monotonic()) if version else None
        stamp = str(int(time.time()))
        receipt = encode({
            "bot_id": telegram_id, "nonce": nonce, "version": version,
            "digest": hashlib.sha256(raw).hexdigest(), "inventory": inventory(presence),
        })
        reply = await client.post(origin + PATH + "/receipt", content=receipt, follow_redirects=False, headers={
            "Content-Type": "application/json", "X-Timestamp": stamp,
            "X-Signature": hmac.digest(secret.encode(), RECEIPT + stamp.encode() + b"\n" + receipt,
                                       "sha256").hex(),
        })
        reply.raise_for_status()
        if reply.status_code != 204:
            raise ValueError("Channel receipt not acknowledged")
    except (httpx.HTTPError, TimeoutError, ValueError, UnicodeError, RecursionError):
        logger.warning("Channel settings not confirmed; local defaults remain available")
