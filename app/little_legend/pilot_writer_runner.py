"""Run a bounded, explicitly authorized text-only pass on one pilot manuscript."""
from __future__ import annotations

import argparse
import asyncio
import os

from app.little_legend.openai_chapter_provider import (
    OpenAIChapterProvider,
    WriterAdapterSettings,
)
from app.little_legend.text_ai_disclosure import configured_text_ai_disclosure
from app.little_legend.writer_runner import validate_operator_configuration

MAX_PILOT_CHAPTERS = 8


async def run_pilot(*, story_id: int, max_chapters: int, execute: bool) -> tuple[str, int]:
    if os.getenv("APP_ENV") != "pilot":
        raise PermissionError("Scoped pilot writer requires APP_ENV=pilot")
    if story_id < 1 or not 1 <= max_chapters <= MAX_PILOT_CHAPTERS:
        raise ValueError("Invalid manuscript scope")
    validate_operator_configuration(execute=execute)
    if not execute:
        return "dry_run", 0

    disclosure = configured_text_ai_disclosure()
    if not disclosure.ready or disclosure.provider.strip().casefold() != "openai":
        raise PermissionError("OpenAI provider disclosure is incomplete")

    from openai import AsyncOpenAI

    from app.little_legend.sketch_worker import run_one_writer_job
    from app.little_legend.writer_queue_store import snapshot_fresh_writer_jobs

    jobs = await snapshot_fresh_writer_jobs(story_id=story_id, max_jobs=max_chapters)
    if not jobs:
        return "idle", 0
    settings = WriterAdapterSettings(
        enabled=True, model="gpt-4o-mini-2024-07-18", max_output_tokens=2500,
    )
    completed = 0
    async with AsyncOpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url="https://api.openai.com/v1",
        max_retries=0,
        timeout=90.0,
    ) as client:
        provider = OpenAIChapterProvider(client=client, settings=settings)
        for job_id in jobs:
            result = await run_one_writer_job(provider, story_id=story_id, job_id=job_id)
            if result["status"] != "completed":
                return "stopped", completed
            completed += 1
    return "completed", completed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Little Legend single-manuscript pilot")
    parser.add_argument("--story-id", type=int, required=True)
    parser.add_argument("--max-chapters", type=int, required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        status, count = asyncio.run(run_pilot(
            story_id=args.story_id, max_chapters=args.max_chapters, execute=args.execute,
        ))
    except Exception:
        print("Little Legend pilot writer: stopped; check scope and configuration")
        return 1
    print(f"Little Legend pilot writer: {status}, chapters completed: {count}")
    return 0 if status in {"dry_run", "completed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
