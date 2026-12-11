"""Operator-only, one-shot Little Legend chapter worker.

Default invocation is a non-billable configuration check. No polling loop,
implicit consent, automatic retry, or deployment startup hook is installed.
"""
from __future__ import annotations

import argparse
import asyncio
import os

from sqlalchemy import select

from app.little_legend.openai_chapter_provider import (
    OpenAIChapterProvider,
    WriterAdapterSettings,
)
from app.little_legend.text_ai_disclosure import configured_text_ai_disclosure


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Little Legend one-shot writer")
    parser.add_argument(
        "--execute", action="store_true",
        help="Explicitly permit one potentially billable provider request",
    )
    parser.add_argument("--story-id", type=int, help="Target one pilot book")
    parser.add_argument("--chapter", type=int, help="Target one chapter number in that book")
    return parser


def validate_operator_configuration(
    *, execute: bool, env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Validate operator intent without revealing credentials or child data."""
    values = os.environ if env is None else env
    if not execute:
        return {"status": "dry_run", "network": "disabled"}
    if values.get("LL_WRITER_ENABLED") != "true":
        raise PermissionError("LL_WRITER_ENABLED=true is required")
    if not values.get("OPENAI_API_KEY", "").strip():
        raise PermissionError("OPENAI_API_KEY is required")
    if not values.get("LL_TEXT_AI_CONSENT_ENABLED") == "true":
        raise PermissionError("Text AI disclosure must be enabled")
    return {"status": "configured", "network": "one_job_only"}


async def pilot_scene_for_chapter(*, story_id: int, chapter: int) -> str:
    """Read the current approved chapter order; do not claim or mutate the queue."""
    from app.database.session import async_session_maker
    from app.little_legend.router import StoryDraft, stories

    async with async_session_maker() as session:
        raw = await session.scalar(select(stories.c.data).where(stories.c.id == story_id))
    if raw is not None:
        draft = StoryDraft.model_validate_json(raw)
        if draft.outline_approved and draft.graph is not None:
            for node in draft.graph.nodes:
                if node.order == chapter:
                    return node.id
    raise PermissionError("Pilot book or approved chapter not found")


async def execute_one_job(*, story_id: int | None = None, chapter: int | None = None) -> dict:
    """Existing worker rechecks each story's consent immediately before dispatch."""
    from openai import AsyncOpenAI

    from app.little_legend.sketch_worker import run_one_writer_job

    if os.getenv("APP_ENV") == "pilot" and (
        story_id is None or chapter is None or not 0 < story_id <= 2_147_483_647 or not 1 <= chapter <= 40
    ):
        raise PermissionError("Pilot execution requires a specific book and chapter")
    if (story_id is not None or chapter is not None) and os.getenv("APP_ENV") != "pilot":
        raise PermissionError("Book and chapter targeting is pilot only")
    scene_id = (
        await pilot_scene_for_chapter(story_id=story_id, chapter=chapter)
        if story_id is not None and chapter is not None else None
    )
    disclosure = configured_text_ai_disclosure()
    if not disclosure.ready:
        raise PermissionError("Text AI provider disclosure is incomplete")
    if disclosure.provider.strip().casefold() != "openai":
        raise PermissionError("Configured disclosure does not match OpenAI adapter")
    settings = WriterAdapterSettings(
        enabled=True,
        model=os.environ.get("LL_WRITER_MODEL", "gpt-4o-mini"),
    )
    async with AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"], max_retries=0) as client:
        provider = OpenAIChapterProvider(client=client, settings=settings)
        if story_id is None:
            return await run_one_writer_job(provider)
        return await run_one_writer_job(provider, story_id=story_id, scene_id=scene_id)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    scoped = args.story_id is not None or args.chapter is not None
    pilot = os.getenv("APP_ENV") == "pilot"
    if scoped and (
        not pilot or args.story_id is None or args.chapter is None
        or not 0 < args.story_id <= 2_147_483_647 or not 1 <= args.chapter <= 40
    ):
        parser.error("book and chapter must both be valid and are supported only in pilot")
    if args.execute and pilot and not scoped:
        parser.error("pilot execution requires --story-id and --chapter")
    validate_operator_configuration(execute=args.execute)
    if not args.execute:
        print("Little Legend writer: dry-run only; no provider calls")
        return 0
    result = asyncio.run(
        execute_one_job(story_id=args.story_id, chapter=args.chapter) if scoped else execute_one_job()
    )
    # Never print child prose, provider errors or personal metadata.
    print(f"Little Legend writer status: {result['status']}")
    return 0 if result["status"] in {"completed", "idle"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
