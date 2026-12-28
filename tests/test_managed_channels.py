"""Synthetic signed channel configuration and genuine webhook entry points, no live messages."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.channels import router as channel_router
from app.channels import service
from app.config import Settings
from app.miniapp import auth
from app.services import managed_channels as managed
from app.services.bot_channels_contract import (
    CHANNELS,
    DOMAIN,
    PATH,
    RECEIPT,
    SIGNATURE_HEADER,
    empty_content,
    encode,
    validate_content,
    validate_inventory,
)


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(managed, "_cached", None)
    monkeypatch.setattr(managed, "_activity", {})


def content():
    data = empty_content()
    data["suppress_whatsapp_preview"] = True
    for channel in CHANNELS:
        data["channels"][channel]["fallback"] = "ru"
        data["channels"][channel]["locales"]["ru"] = {
            "welcome": f"Добро пожаловать в {channel}", "cta": "Открыть мастерскую",
        }
    data["channels"]["discord"]["locales"]["uk"] = {"welcome": "Привіт", "cta": "Відкрити"}
    return data


def settings():
    return Settings(
        _env_file=None, channel_link_secret="synthetic-channel-link-secret-only",
        miniapp_url="https://studio.example.test/start?source=own",
        meta_verify_token="fake-verify", meta_app_secret="fake-signature",
        whatsapp_access_token="fake-whatsapp", whatsapp_phone_number_id="12345",
        messenger_page_access_token="fake-messenger",
        instagram_access_token="fake-instagram", instagram_business_account_id="67890",
        viber_auth_token="fake-viber", slack_signing_secret="fake-slack",
        slack_bot_token="fake-slack-bot", discord_public_key="a" * 64,
    )


def test_inventory_truthful_and_has_no_secrets():
    cfg = settings()
    status = managed.readiness(cfg)
    assert all(all(flags.values()) for flags in status.values())
    cfg.instagram_business_account_id = ""
    cfg.discord_public_key = "not-a-public-key"
    status = managed.readiness(cfg)
    assert not status["instagram"]["destination"]
    assert not status["discord"]["interaction_key"]
    assert all(status["messenger"].values())  # existing /me fallback
    assert "fake-" not in repr(status) and "12345" not in repr(status)
    managed.observe("whatsapp", "handled")
    report = managed.inventory(status)
    assert report["whatsapp"]["activity"]["state"] == "handled"
    assert report["whatsapp"]["activity"]["at"] % 60 == 0
    assert report["slack"]["activity"]["state"] == "unknown"
    validate_inventory(report)
    assert managed.inventory(None)["instagram"]["checks"]["destination"] is None


@pytest.mark.parametrize("bad", ["<script>", "@everyone", "https://evil.example", "www.example.org", "example.org", "пример.укр", "javascript:alert"])
def test_admin_copy_cannot_add_untrusted_links_or_mentions(bad):
    data = content()
    data["channels"]["whatsapp"]["locales"]["ru"]["cta"] = bad
    with pytest.raises(ValueError):
        validate_content(data)


@pytest.mark.asyncio
async def test_signed_package_receipt_expiry_old_portal_and_malicious_content(monkeypatch):
    secret = "a" * 64
    clock = 100
    monkeypatch.setattr(managed.time, "monotonic", lambda: clock)
    state = {"version": 1, "content": content()}
    receipts = []
    mode = "ok"

    def transport(request):
        if request.method == "POST":
            body = request.content
            expected = hmac.digest(
                secret.encode(), RECEIPT + request.headers["X-Timestamp"].encode() + b"\n" + body, "sha256",
            ).hex()
            assert request.headers["X-Signature"] == expected
            obj = json.loads(body)
            assert obj["digest"] == hashlib.sha256(encode(state)).hexdigest()
            assert obj["inventory"]["whatsapp"]["checks"]["delivery_token"] is True
            assert "fake" not in repr(obj["inventory"])
            receipts.append(obj["version"])
            return httpx.Response(204)
        assert request.url.path == PATH
        nonce = request.headers["X-Nonce"]
        intent = f"GET\n{PATH}\n{request.headers['X-Timestamp']}\n{nonce}\n123".encode()
        assert request.headers["X-Signature"] == hmac.digest(secret.encode(), intent, "sha256").hex()
        if mode == "old":
            return httpx.Response(404)
        raw = encode(state)
        signed = hmac.digest(secret.encode(), DOMAIN + nonce.encode() + b"\n" + raw, "sha256").hex()
        return httpx.Response(200, content=raw, headers={SIGNATURE_HEADER: signed if mode != "bad" else "x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        opts = dict(key="food_porn", secret=secret, telegram_id=123, presence=managed.readiness(settings()))
        await managed.refresh(client, origin="https://other.invalid", **opts)
        assert managed.current() is None and not receipts
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert managed.current() == content() and receipts == [1]
        mode = "bad"
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert managed.current() == content() and receipts == [1]
        mode = "ok"
        state["content"]["channels"]["slack"]["token"] = "injected"
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert managed.current() == content() and receipts == [1]
        mode = "old"
        clock += managed.TTL_SECONDS
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert managed.current() is None
        mode = "ok"
        state = {"version": 0, "content": empty_content()}
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert managed.current() is None and receipts == [1, 0]


@pytest.mark.parametrize("channel", CHANNELS)
def test_welcome_preserves_signed_identity_and_fallback(channel, monkeypatch):
    cfg = settings()
    monkeypatch.setattr(auth, "get_settings", lambda: cfg)
    event = service.InboundEvent(channel, "synthetic-event", "synthetic-user", locale_supplied=False)
    baseline = service.welcome_text(cfg, event)
    assert "Open the Food Porn gift studio" in baseline
    baseline_token = parse_qs(urlparse(baseline.split()[-1]).query)["channel_token"][0]
    assert auth.verify_channel_token(baseline_token)["language_code"] == "en"
    monkeypatch.setattr(managed, "_cached", (content(), managed.time.monotonic()))
    changed = service.welcome_text(cfg, event)
    assert f"Добро пожаловать в {channel}" in changed
    assert "Открыть мастерскую:" in changed
    parsed = urlparse(changed.split()[-1])
    assert parsed.hostname == "studio.example.test" and parse_qs(parsed.query)["source"] == ["own"]
    user = auth.verify_channel_token(parse_qs(parsed.query)["channel_token"][0])
    assert user["external_user_id"] == event.sender_id and user["source_channel"] == channel
    assert user["language_code"] == "ru"
    assert user["id"] == auth.verify_channel_token(baseline_token)["id"]


def test_locale_hint_and_known_language_override_default(monkeypatch):
    cfg = settings()
    monkeypatch.setattr(auth, "get_settings", lambda: cfg)
    monkeypatch.setattr(managed, "_cached", (content(), managed.time.monotonic()))
    event = service.InboundEvent("discord", "event", "user", locale_supplied=False, locale_hint="uk-UA")
    msg = service.welcome_text(cfg, event)
    assert msg.startswith("Привіт\n\nВідкрити:")
    event = service.InboundEvent("viber", "event", "user", language="en")
    assert service.welcome_text(cfg, event).startswith("💛 Open the Food Porn gift studio:")


def test_signed_webhooks_use_existing_inbound_adapters_without_send(monkeypatch):
    cfg = settings()
    key = Ed25519PrivateKey.generate()
    cfg.discord_public_key = key.public_key().public_bytes_raw().hex()
    monkeypatch.setattr(channel_router, "get_settings", lambda: cfg)
    monkeypatch.setattr(auth, "get_settings", lambda: cfg)
    monkeypatch.setattr(managed, "_cached", (content(), managed.time.monotonic()))
    claim = AsyncMock(return_value=True)
    monkeypatch.setattr(service, "claim_event", claim)
    monkeypatch.setattr(service, "mark_event", AsyncMock())
    meta, viber, slack = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(service, "send_meta", meta)
    monkeypatch.setattr(service, "send_viber", viber)
    monkeypatch.setattr(service, "send_slack", slack)
    app = FastAPI()
    app.include_router(channel_router.router)
    client = TestClient(app)
    # Meta uses the existing shared HMAC verification path. No actual outbound HTTP.
    for kind in ("page", "instagram", "whatsapp_business_account"):
        if kind == "whatsapp_business_account":
            obj = {"object": kind, "entry": [{"changes": [{"value": {"messages": [{"id": "event", "from": "user"}]}}]}]}
        else:
            obj = {"object": kind, "entry": [{"messaging": [{"sender": {"id": "user"}, "message": {"mid": "event"}}]}]}
        raw = encode(obj)
        assert client.post("/channels/meta/webhook", content=raw, headers={"X-Hub-Signature-256": "bad"}).status_code == 401
        signed = "sha256=" + hmac.digest(b"fake-signature", raw, "sha256").hex()
        assert client.post("/channels/meta/webhook", content=raw, headers={"X-Hub-Signature-256": signed}).status_code == 200
        assert "Открыть мастерскую:" in meta.await_args.args[2]
    assert meta.await_count == 3
    raw = encode({"event": "message", "sender": {"id": "user", "language": "ru"}, "message_token": "1"})
    assert client.post("/channels/viber/webhook", content=raw).status_code == 401
    assert client.post("/channels/viber/webhook", content=raw, headers={
        "X-Viber-Content-Signature": hmac.digest(b"fake-viber", raw, "sha256").hex(),
    }).status_code == 200
    assert "Добро пожаловать в viber" in viber.await_args.args[2]
    stamp = str(int(time.time()))
    raw = encode({"type": "event_callback", "event_id": "1", "event": {
        "type": "message", "user": "user", "channel": "synthetic-room",
    }})
    signature = "v0=" + hmac.digest(b"fake-slack", b"v0:" + stamp.encode() + b":" + raw, "sha256").hex()
    assert client.post("/channels/slack/events", content=raw, headers={
        "X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": signature,
    }).status_code == 200
    assert slack.await_args.args[1].reply_target == "synthetic-room"
    raw = encode({"type": 2, "id": "1", "user": {"id": "user"}, "locale": "uk-UA"})
    assert client.post("/channels/discord/interactions", content=raw).status_code == 401
    result = client.post("/channels/discord/interactions", content=raw, headers={
        "X-Signature-Timestamp": stamp, "X-Signature-Ed25519": key.sign(stamp.encode() + raw).hex(),
    })
    assert result.status_code == 200 and result.json()["data"]["flags"] == 64
    assert result.json()["data"]["content"].startswith("Привіт\n\nВідкрити:")
    assert len(managed._activity) == 6 and all(state == "handled" for state, _ in managed._activity.values())
    # Provider retry claims false, no additional outbound mock.
    claim.return_value = False
    raw = encode({"object": "page", "entry": [{"messaging": [{"sender": {"id": "user"}, "message": {"mid": "event"}}]}]})
    signed = "sha256=" + hmac.digest(b"fake-signature", raw, "sha256").hex()
    assert client.post("/channels/meta/webhook", content=raw, headers={"X-Hub-Signature-256": signed}).status_code == 200
    assert meta.await_count == 3


@pytest.mark.asyncio
async def test_whatsapp_preview_setting_changes_existing_payload_only(monkeypatch):
    cfg = settings()
    seen = []
    factory = httpx.AsyncClient

    def transport(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **_: factory(transport=httpx.MockTransport(transport)))
    event = service.InboundEvent("whatsapp", "event", "synthetic-user")
    await service.send_meta(cfg, event, "same signed link")
    monkeypatch.setattr(managed, "_cached", (content(), managed.time.monotonic()))
    await service.send_meta(cfg, event, "same signed link")
    assert seen[0]["text"]["preview_url"] is True and seen[1]["text"]["preview_url"] is False
    seen[0]["text"]["preview_url"] = False
    assert seen[0] == seen[1]
