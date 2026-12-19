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


@pytest.mark.asyncio
async def test_extended_plan_uses_separate_signature_and_falls_back_only_on_missing_route(monkeypatch):
    secret = "y" * 64
    monkeypatch.setattr(graph, "_cached", None)
    paths = []
    state = "extended"

    def response(request):
        path = request.url.path
        paths.append(path)
        extended = path == graph.EXTENDED_PATH
        if state == "old_server" and extended:
            return httpx.Response(404)
        nonce, stamp = request.headers["X-Nonce"], request.headers["X-Timestamp"]
        intent = f"GET\n{path}\n{stamp}\n{nonce}\n100".encode()
        assert request.headers["X-Signature"] == hmac.digest(secret.encode(), intent, "sha256").hex()
        raw = (b'{"version":2,"steps":["mood","appearance","dishes","spread","cover","review"]}'
               if extended else b'{"version":1,"steps":["appearance","mood","dishes"]}')
        domain = b"MENU-V2\n" if extended and state != "wrong_signature" else b"MENU-V1\n"
        signature = hmac.digest(secret.encode(), domain + nonce.encode() + b"\n" + raw, "sha256").hex()
        return httpx.Response(200, content=raw, headers={"X-Graph-Signature": signature})

    opts = dict(origin=graph.ORIGIN, key="food_porn", secret=secret, telegram_id=100, prefer_extended=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        await graph.refresh(client, **opts)
        assert graph.current_plan().photo_first == "spread"
        state = "wrong_signature"
        paths.clear()
        await graph.refresh(client, **opts)
        assert paths == [graph.EXTENDED_PATH]
        assert graph.current_plan().photo_first == "spread"
        state = "old_server"
        paths.clear()
        await graph.refresh(client, **opts)
        assert paths == [graph.EXTENDED_PATH, graph.PATH]
        assert graph.current_plan().photo_first is None


@pytest.mark.asyncio
async def test_meal_graph_requires_two_valid_signed_routes(monkeypatch):
    secret = "k" * 64
    monkeypatch.setattr(graph, "_cached", None)
    steps = (
        b'{"version":5,"routes":{"breakfast":["mood","appearance","dishes","cover","spread","review"],'
        b'"dinner":["appearance","mood","cuisine","spread","cover","review"]}}'
    )
    valid = True
    receipts = []
    receipt_status = 204

    def response(request):
        if request.method == "POST":
            assert request.url.path == graph.RECEIPT_PATH
            assert request.content == b'{"bot_id":100,"version":5}'
            raw = request.headers["X-Timestamp"].encode() + b"\n" + request.content
            assert request.headers["X-Signature"] == hmac.digest(secret.encode(), b"MENU-RECEIPT-V1\n" + raw,
                                                                "sha256").hex()
            assert graph.current_plan().version == 5
            receipts.append(request.content)
            return httpx.Response(receipt_status)
        assert request.url.path == graph.ROUTES_PATH
        nonce = request.headers["X-Nonce"]
        body = steps if valid else steps.replace(b'"cuisine"', b'"unsupported"')
        signature = hmac.digest(secret.encode(), b"MENU-V3\n" + nonce.encode() + b"\n" + body, "sha256").hex()
        return httpx.Response(200, content=body, headers={"X-Graph-Signature": signature})

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        opts = dict(origin=graph.ORIGIN, key="food_porn", secret=secret, telegram_id=100, prefer_routes=True)
        await graph.refresh(client, **opts)
        initial = graph.current_plan()
        assert initial.for_meal("breakfast").entry_stage == "mood_then_appearance"
        assert not initial.for_meal("breakfast").prefers_cuisine
        assert initial.for_meal("dinner").entry_stage == "appearance_then_mood"
        assert initial.for_meal("dinner").photo_first == "spread" and initial.for_meal("dinner").prefers_cuisine
        assert len(receipts) == 1
        valid = False
        await graph.refresh(client, **opts)
        assert graph.current_plan() is initial and len(receipts) == 1
        valid = True
        for status in (404, 503):
            receipt_status = status
            await graph.refresh(client, **opts)
            assert graph.current_plan() == initial
        assert len(receipts) == 3


def test_flexible_protocol_validates_text_and_cannot_skip_required_photos():
    payload = {
        "version": 2,
        "routes": {
            "breakfast": ["mood", "dishes", "cover", "spread", "review"],
            "dinner": ["cuisine", "spread", "cover", "review"],
        },
        "intros": {"breakfast": {"type": "file", "value": "Скачать пример"}, "dinner": None},
    }
    result = graph._decode_plan(payload, 4)
    assert result.entry_stage == "mood_final"
    assert result.intro == ("file", "Скачать пример")
    assert result.for_meal("dinner").entry_stage is None
    assert result.for_meal("dinner").photo_first == "spread"
    payload["intros"]["breakfast"]["value"] = "a" * 65
    with pytest.raises(ValueError):
        graph._decode_plan(payload, 4)
    payload["intros"]["breakfast"] = None
    payload["routes"]["dinner"].remove("cover")
    with pytest.raises(ValueError):
        graph._decode_plan(payload, 4)
