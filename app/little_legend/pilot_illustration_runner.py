"""One fixed pilot batch, with no generic polling or automatic paid retries."""
from __future__ import annotations

import argparse
import asyncio
import os

from app.little_legend.image_ai_consent import configured_image_ai_disclosure

MAX_PILOT_IMAGES = 4


async def run_pilot(
    *, story_id: int, count: int, execute: bool, with_cover: bool = False,
) -> tuple[str, int]:
    if os.getenv("APP_ENV") != "pilot" or story_id < 1 or not 1 <= count <= MAX_PILOT_IMAGES:
        raise PermissionError("An explicit pilot story and count are required")
    if not execute:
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
    from app.little_legend.illustration_queue_store import snapshot_pilot_illustrations
    from app.little_legend.illustration_runner import process_next_illustration
    from app.little_legend.openai_illustration_provider import (
        IllustrationSettings,
        OpenAIIllustrationProvider,
    )

    store = configured_generated_art_store()
    if with_cover:
        job_ids = await snapshot_pilot_illustrations(
            story_id=story_id, expected_count=count + 1, require_cover=True,
        )
    else:
        job_ids = await snapshot_pilot_illustrations(story_id=story_id, expected_count=count)
    await asyncio.to_thread(store.verify_bucket_access)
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
            except Exception:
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
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    try:
        status, count = asyncio.run(run_pilot(
            story_id=args.story_id, count=args.count, execute=args.execute, with_cover=args.with_cover,
        ))
    except Exception:
        print("Little Legend image pilot: stopped before dispatch; check configuration")
        return 1
    print(f"Little Legend image pilot: {status}, images stored: {count}")
    return 0 if status in {"dry_run", "completed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
