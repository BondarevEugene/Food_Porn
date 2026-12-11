"""One fixed pilot batch, with no generic polling or automatic paid retries."""
from __future__ import annotations

import argparse
import asyncio
import os
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import select

from app.little_legend.image_ai_consent import configured_image_ai_disclosure

MAX_PILOT_IMAGES = 5
MAX_PILOT_CHAPTERS_WITH_SEPARATE_COVER = 4


async def _check_budget(story_id: int, job_ids: tuple[str, ...], limit: int) -> None:
    """Read-only batch check; each paid job still gets its own atomic fence."""
    from app.database.session import async_session_maker
    from app.little_legend.art_preflight import require_book_art_ready
    from app.little_legend.book_budget_store import BookBudget, available_micro_usd, book_budgets
    from app.little_legend.illustration_queue_store import IllustrationJob, illustration_jobs
    from app.little_legend.image_ai_consent import consent_allows_image_ai
    from app.little_legend.router import StoryDraft, stories
    from app.little_legend.writer_queue import JobStatus

    async with async_session_maker() as session:
        row = (await session.execute(select(stories.c.owner_id, stories.c.data).where(
            stories.c.id == story_id,
        ))).one_or_none()
        if row is None:
            raise PermissionError("Pilot story not found")
        owner, raw = row
        draft = StoryDraft.model_validate_json(raw)
        require_book_art_ready(draft)
        if not consent_allows_image_ai(draft.image_ai_consent, configured_image_ai_disclosure()):
            raise PermissionError("Live consent does not match disclosure")
        raws = (await session.scalars(select(illustration_jobs.c.payload).where(
            illustration_jobs.c.story_id == story_id,
            illustration_jobs.c.owner_id == owner,
            illustration_jobs.c.job_id.in_(job_ids),
        ))).all()
        jobs = [IllustrationJob.model_validate_json(raw_job) for raw_job in raws]
        expected = {node.id for node in draft.graph.nodes}
        revisions = {ch.scene_id: ch.revision for ch in draft.manuscript.chapters}
        if len(jobs) != len(expected) or {job.scene_id for job in jobs} != expected or any(
            job.attempt != 0 or job.provider_dispatched_at is not None or job.status != JobStatus.QUEUED
            or job.premium_manifest_fingerprint is not None or job.estimated_cost_usd <= 0
            or job.expected_revision != revisions[job.scene_id] for job in jobs
        ):
            raise PermissionError("Pilot batch is not fresh, complete and current")
        total = sum(int(
            (Decimal(str(job.estimated_cost_usd)) * 1_000_000).to_integral_value(rounding=ROUND_CEILING)
        ) for job in jobs)
        row = (await session.execute(select(book_budgets).where(
            book_budgets.c.story_id == story_id, book_budgets.c.owner_id == owner,
        ))).mappings().one_or_none()
        if row is None or not 0 < total <= limit <= 600_000:
            raise PermissionError("Pilot batch exceeds its approved reservation")
        if available_micro_usd(BookBudget.model_validate(dict(row))) < total:
            raise PermissionError("Book does not have enough remaining budget")


async def run_pilot(
    *, story_id: int, count: int, execute: bool, with_cover: bool = False,
    recover_cover: bool = False, preflight: bool = False, max_estimated_micro_usd: int | None = None,
) -> tuple[str, int]:
    max_count = MAX_PILOT_CHAPTERS_WITH_SEPARATE_COVER if with_cover else MAX_PILOT_IMAGES
    if os.getenv("APP_ENV") != "pilot" or story_id < 1 or not 1 <= count <= max_count:
        raise PermissionError("An explicit pilot story and count are required")
    if recover_cover and not with_cover:
        raise PermissionError("Cover recovery requires a cover batch")
    if preflight and (execute or with_cover or recover_cover or max_estimated_micro_usd is None):
        raise PermissionError("Preflight is a separate read-only check for a capped chapter batch")
    if max_estimated_micro_usd is not None and (with_cover or not 1 <= max_estimated_micro_usd <= 600_000):
        raise PermissionError("Invalid chapter batch cap")
    if count == 5 and max_estimated_micro_usd is None:
        raise PermissionError("Five chapters require an explicit batch cap")
    if not execute and not preflight:
        return "dry_run", 0
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    disclosure = configured_image_ai_disclosure()
    if (
        not api_key or os.getenv("LL_ILLUSTRATION_ENABLED") != "true"
        or not disclosure.ready or disclosure.provider.strip().casefold() != "openai"
    ):
        raise PermissionError("Pilot image provider or consent is not configured")

    from openai import AsyncOpenAI

    from app.little_legend.art_storage_config import configured_generated_art_store
    from app.little_legend.illustration_queue_store import (
        recover_undispatched_pilot_cover,
        snapshot_pilot_illustrations,
    )
    from app.little_legend.illustration_runner import process_next_illustration
    from app.little_legend.openai_illustration_provider import (
        IllustrationSettings,
        OpenAIIllustrationProvider,
    )

    store = configured_generated_art_store()
    await asyncio.to_thread(store.verify_bucket_access)
    if recover_cover:
        repaired = await recover_undispatched_pilot_cover(
            story_id=story_id, chapter_count=count,
        )
        print(f"Little Legend image pilot: pre-dispatch cover recovered: {repaired}", flush=True)
    if with_cover:
        job_ids = await snapshot_pilot_illustrations(
            story_id=story_id, expected_count=count + 1, require_cover=True,
        )
    else:
        job_ids = await snapshot_pilot_illustrations(story_id=story_id, expected_count=count)
    if max_estimated_micro_usd is not None:
        await _check_budget(story_id, job_ids, max_estimated_micro_usd)
    if preflight:
        return "preflight_ok", len(job_ids)
    completed = 0
    async with AsyncOpenAI(
        api_key=api_key, base_url="https://api.openai.com/v1", max_retries=0, timeout=90.0,
    ) as client:
        provider = OpenAIIllustrationProvider(
            client=client,
            settings=IllustrationSettings(
                enabled=True, model="gpt-image-2-2026-04-21", quality="medium", size="1536x1024",
                max_prompt_bytes=10_000,
            ),
        )
        cover_provider = OpenAIIllustrationProvider(
            client=client,
            settings=IllustrationSettings(
                enabled=True, model="gpt-image-2-2026-04-21", quality="high", size="1024x1536",
                max_prompt_bytes=10_000,
            ),
        ) if with_cover else provider
        for index, job_id in enumerate(job_ids):
            try:
                done = await process_next_illustration(
                    illustrator=cover_provider if index == 0 else provider,
                    store=store, story_id=story_id, job_id=job_id,
                )
            except Exception as exc:
                # Report only the class, not provider responses, content or credentials.
                print(f"Little Legend image pilot failure class: {type(exc).__name__}", flush=True)
                return "stopped", completed
            if not done:
                return "stopped", completed
            completed += 1
    return "completed", completed


def main() -> int:
    parser = argparse.ArgumentParser(description="Little Legend single-book image pilot")
    parser.add_argument("--story-id", type=int, required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--with-cover", action="store_true")
    parser.add_argument("--recover-cover-preflight", action="store_true")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--max-estimated-micro-usd", type=int)
    args = parser.parse_args()
    try:
        status, count = asyncio.run(run_pilot(
            story_id=args.story_id, count=args.count, execute=args.execute, with_cover=args.with_cover,
            recover_cover=args.recover_cover_preflight, preflight=args.preflight,
            max_estimated_micro_usd=args.max_estimated_micro_usd,
        ))
    except Exception as exc:
        print(f"Little Legend image pilot: stopped before dispatch ({type(exc).__name__})", flush=True)
        return 1
    unit = "fresh jobs checked" if status == "preflight_ok" else "images stored"
    print(f"Little Legend image pilot: {status}, {unit}: {count}", flush=True)
    return 0 if status in {"dry_run", "preflight_ok", "completed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
