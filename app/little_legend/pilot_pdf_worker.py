"""Private, pilot-only PDF assembler. No Telegram client or AI dispatch."""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import socket
import sys
from typing import Annotated

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.database.session import async_session_maker
from app.little_legend.art_storage_config import configured_generated_art_store
from app.little_legend.illustration_queue_store import list_owner_illustration_jobs
from app.little_legend.pilot_pdf import assemble_pilot_pdf
from app.little_legend.router import StoryDraft, stories

log = logging.getLogger("little_legend.pdf")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_render_slot = asyncio.Lock()


class RenderRequest(BaseModel):
    story_id: int = Field(gt=0)
    owner_id: int = Field(gt=0, le=2**63 - 1)


def _pilot_story() -> int | None:
    try:
        story_id = int(os.environ.get("LL_PILOT_COVER_STORY_ID", "0"))
    except ValueError:
        return None
    if os.getenv("APP_ENV") == "pilot" and story_id > 0:
        return story_id
    return None


async def _render(story_id: int, owner_id: int) -> bytes:
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        ))).scalar_one_or_none()
    if raw is None:
        raise PermissionError("No matching story")
    draft = StoryDraft.model_validate_json(raw)
    jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner_id)
    return await asyncio.to_thread(
        assemble_pilot_pdf, draft, story_id=story_id, owner_id=owner_id, jobs=jobs,
        store=configured_generated_art_store(),
    )


@app.get("/health")
async def health() -> dict[str, str]:
    if _pilot_story() is None or len(os.getenv("LL_PDF_INTERNAL_TOKEN", "")) < 32:
        raise HTTPException(status_code=503, detail="PDF service is not configured")
    return {"status": "ok", "service": "little-legend-pdf"}


@app.post("/internal/pdf")
async def render(
    request: RenderRequest, authorization: Annotated[str, Header()] = "",
) -> Response:
    await health()
    expected = "Bearer " + os.environ["LL_PDF_INTERNAL_TOKEN"]
    if not secrets.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Unauthorized")
    if request.story_id != _pilot_story():
        raise HTTPException(status_code=404, detail="Book not found")
    if _render_slot.locked():
        raise HTTPException(status_code=429, detail="PDF service is busy")
    async with _render_slot:
        try:
            pdf = await _render(request.story_id, request.owner_id)
        except PermissionError:
            log.info("pdf_render_blocked story_id=%d", request.story_id)
            raise HTTPException(status_code=409, detail="Book materials are not ready") from None
        except Exception as exc:
            log.error("pdf_render_failed story_id=%d error=%s", request.story_id, type(exc).__name__)
            raise HTTPException(status_code=503, detail="PDF rendering failed") from None
        log.info("pdf_render_ready story_id=%d bytes=%d", request.story_id, len(pdf))
        return Response(pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})


async def _smoke() -> None:
    """Read a single configured pilot book and verify all inputs, without sending or storing it."""
    await health()
    story_id = _pilot_story()
    async with async_session_maker() as session:
        owner_id = (await session.execute(
            select(stories.c.owner_id).where(stories.c.id == story_id),
        )).scalar_one()
    pdf = await _render(story_id, owner_id)
    print(f"PDF smoke passed: story_id={story_id}, bytes={len(pdf)}", flush=True)


def _serve() -> None:
    # Railway and private clients can reach different address families.
    port = int(os.environ.get("PORT", "8080"))
    config = uvicorn.Config(app, port=port, access_log=False)
    with socket.create_server(
        ("::", port), family=socket.AF_INET6, dualstack_ipv6=True, backlog=32,
    ) as listener:
        print(f"PDF API listening (IPv4/IPv6) on port {port}", flush=True)
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    if sys.argv[1:] == ["--serve"]:
        _serve()
    elif not sys.argv[1:]:
        try:
            asyncio.run(asyncio.wait_for(_smoke(), timeout=45))
        except Exception as exc:
            print(f"PDF smoke failed: {type(exc).__name__}", flush=True)
            raise SystemExit(1) from None
    else:
        raise SystemExit("Usage: pilot_pdf_worker [--serve]")
