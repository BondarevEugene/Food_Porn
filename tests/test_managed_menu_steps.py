"""Food_Porn consumes only an authenticated allowlisted menu plan."""
import hashlib
import hmac
import re

import httpx
import pytest

from app.services import managed_menu_steps as graph


@pytest.mark.asyncio
async def test_food_porn_refresh_consumes_only_current_signed_release(monkeypatch):
    secret = "x" * 64
    clock = 50
    raw = b'{"version":1,"steps":["appearance","mood","dishes"]}'
    calls = 0
    alter = False

    def response(request):
        nonlocal calls
        calls += 1
        assert request.url.path == graph.PATH
        nonce, stamp = request.headers["X-Nonce"], request.headers["X-Timestamp"]
        assert re.fullmatch(r"[a-f0-9]{32}", nonce)
        data = f"GET\n{graph.PATH}\n{stamp}\n{nonce}\n100".encode()
        assert request.headers["X-Signature"] == hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()
        sign = hmac.digest(secret.encode(), b"MENU-V1\n" + nonce.encode() + b"\n" + raw, "sha256").hex()
        return httpx.Response(200, content=raw + b" " if alter else raw, headers={"X-Graph-Signature": sign})

    monkeypatch.setattr(graph, "_cached", None)
    monkeypatch.setattr(graph.time, "monotonic", lambda: clock)
    opts = {"key": "food_porn", "secret": secret, "telegram_id": 100}
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        await graph.refresh(client, origin="https://another.example", **opts)
        assert not calls and graph.current_plan() is None
        await graph.refresh(client, origin=graph.ORIGIN, **opts)
        assert graph.start_stage() == "appearance_then_mood"
        alter = True
        clock += graph.TTL_SECONDS + 1
        await graph.refresh(client, origin=graph.ORIGIN, **opts)
        assert graph.current_plan() is None
        assert calls == 2
        alter = False
        raw = b'{"version":0,"steps":["mood","appearance","dishes"]}'
        await graph.refresh(client, origin=graph.ORIGIN, **opts)
        assert graph.current_plan() is None
