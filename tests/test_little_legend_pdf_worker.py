"""Exercise the PDF service boundary and Telegram handoff without live credentials."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.bot.handlers import little_legend_illustrations as ui
from app.little_legend import pilot_pdf_client as transport
from app.little_legend import pilot_pdf_worker as worker


async def _dispatch_test_send(*, owner_id, story_id, send):
    from app.little_legend.production_effect_ledger import EffectStatus

    assert await send() == 123
    return EffectStatus.CONFIRMED


TOKEN = "t" * 48
PDF = b"%PDF-1.4\nsynthetic test bytes"


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("LL_PILOT_COVER_STORY_ID", "2")
    monkeypatch.setenv("LL_PILOT_PDF_ENABLED", "true")
    monkeypatch.setenv("LL_PILOT_PDF_WORKER_URL", "http://ll-pdf.railway.internal:8080")
    monkeypatch.setenv("LL_PDF_INTERNAL_TOKEN", TOKEN)


def test_service_checks_auth_and_book_before_rendering(pilot, monkeypatch):
    render = AsyncMock(return_value=PDF)
    monkeypatch.setattr(worker, "_render", render)
    with TestClient(worker.app) as client:
        assert client.get("/health").json()["service"] == "little-legend-pdf"
        data = {"story_id": 2, "owner_id": 9}
        assert client.post("/internal/pdf", json=data).status_code == 401
        assert client.post(
            "/internal/pdf", json={"story_id": 3, "owner_id": 9},
            headers={"Authorization": f"Bearer {TOKEN}"},
        ).status_code == 404
        render.assert_not_awaited()
        result = client.post(
            "/internal/pdf", json=data, headers={"Authorization": f"Bearer {TOKEN}"},
        )
        assert result.content == PDF
        assert result.headers["cache-control"] == "no-store"
        render.assert_awaited_once_with(2, 9)


def test_service_maps_not_ready_and_never_exposes_exception_details(pilot, monkeypatch):
    render = AsyncMock(side_effect=[PermissionError(), RuntimeError("private detail")])
    monkeypatch.setattr(worker, "_render", render)
    with TestClient(worker.app) as client:
        for expected in (409, 503):
            result = client.post(
                "/internal/pdf", json={"story_id": 2, "owner_id": 9},
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert result.status_code == expected
            assert "private detail" not in result.text


@pytest.mark.asyncio
async def test_transport_and_worker_agree_on_the_request(pilot, monkeypatch):
    monkeypatch.setattr(worker, "_render", AsyncMock(return_value=PDF))
    original = httpx.AsyncClient

    def use_asgi(**kwargs):
        return original(transport=httpx.ASGITransport(app=worker.app), **kwargs)

    monkeypatch.setattr(transport.httpx, "AsyncClient", use_asgi)
    assert await transport.request_pilot_pdf(story_id=2, owner_id=9) == PDF
    with pytest.raises(PermissionError):
        await transport.request_pilot_pdf(story_id=3, owner_id=9)


@pytest.mark.asyncio
async def test_bot_uses_only_the_worker_and_handles_failure(pilot, monkeypatch):
    monkeypatch.setattr(ui, "_load_owned", AsyncMock(return_value=object()))
    local = MagicMock(side_effect=AssertionError("No local work in remote mode"))
    monkeypatch.setattr(ui, "assemble_pilot_pdf", local)
    remote = AsyncMock(side_effect=[PDF, RuntimeError("worker unavailable")])
    monkeypatch.setattr(ui, "request_pilot_pdf", remote)

    callback = MagicMock()
    callback.data = "ll_pilot_pdf:2"
    callback.from_user.id = 9
    callback.message.chat.type = "private"
    callback.message.answer = AsyncMock()
    monkeypatch.setattr(ui, "get_pilot_delivery", AsyncMock(return_value=None))
    monkeypatch.setattr(ui, "dispatch_pilot_pdf", _dispatch_test_send)
    callback.message.answer_document = AsyncMock(return_value=SimpleNamespace(message_id=123))
    callback.answer = AsyncMock()
    await ui.send_pilot_pdf(callback)
    await ui.send_pilot_pdf(callback)
    assert callback.message.answer_document.await_count == 1
    assert callback.message.answer_document.await_args.args[0].data == PDF
    assert "Материалы книги сохранены" in callback.message.answer.await_args.args[0]
    local.assert_not_called()
