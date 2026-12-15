"""Only the runtime's own Telegram identity may be sent as fleet telemetry."""

import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.bot.handlers import admin
from app.config import Settings
from app.services.fleet_heartbeat import FleetHeartbeat


@pytest.mark.asyncio
async def test_heartbeat_uses_get_me_and_never_sends_bot_token():
    secret = "only-a-test-secret-with-32-characters"
    bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=555, username="My_test_bot")))
    settings = Settings(_env_file=None, omni_fleet_crm_url="https://registry.example",
                        omni_fleet_bot_key="food_porn", omni_fleet_ingest_secret=secret)
    sender = FleetHeartbeat.from_settings(settings)

    def verify(request):
        assert request.url.path == "/api/v1/events"
        assert request.headers["X-Bot-Key"] == "food_porn"
        raw = request.headers["X-Timestamp"].encode() + b"." + request.content
        assert hmac.compare_digest(request.headers["X-Signature"], hmac.new(
            secret.encode(), raw, hashlib.sha256,
        ).hexdigest())
        body = json.loads(request.content)
        assert body["type"] == "bot.fleet_heartbeat"
        assert body["data"] == {"telegram_bot_id": 555, "telegram_username": "My_test_bot"}
        assert len(body["event_id"]) == 32
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(verify)) as client:
        await sender.send_once(bot, client)
    bot.get_me.assert_awaited_once_with(request_timeout=5)


def test_disabled_and_invalid_destination_do_not_start_integration():
    assert FleetHeartbeat.from_settings(Settings(_env_file=None)) is None
    assert FleetHeartbeat.from_settings(Settings(
        _env_file=None, omni_fleet_crm_url="http://registry.example",
        omni_fleet_ingest_secret="unit-test-only-secret-very-long",
    )) is None


@pytest.mark.asyncio
async def test_fleet_deep_link_reuses_admin_route_and_middleware(monkeypatch):
    handlers = [h for h in admin.router.message.handlers if h.callback is admin.admin_panel_command]
    message = SimpleNamespace(
        text="/start fleet_crm", from_user=SimpleNamespace(id=123, username="tester"),
        chat=SimpleNamespace(type="private"), answer=AsyncMock(),
    )
    assert any([(await handler.check(message))[0] for handler in handlers])
    assert any(isinstance(m, admin.AdminOnly) for m in admin.router.message.middleware)
    guard = admin.AdminOnly()
    access = AsyncMock(return_value=False)
    monkeypatch.setattr(admin, "has_admin_access", access)
    target = AsyncMock()
    await guard(target, message, {})
    target.assert_not_awaited()
    access.return_value = True
    message.chat.type = "group"
    await guard(target, message, {})
    target.assert_not_awaited()
    message.chat.type = "private"
    await guard(target, message, {})
    target.assert_awaited_once()
