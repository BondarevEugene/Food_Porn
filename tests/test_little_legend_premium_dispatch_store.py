"""Premium claim and paid dispatch use separate, fail-closed paths."""
import inspect

import pytest

from app.little_legend.premium_dispatch_store import (
    claim_next_premium_illustration_job,
    fence_premium_illustration_dispatch,
)


def test_premium_claim_skips_legacy_and_uses_leases():
    source = inspect.getsource(claim_next_premium_illustration_job)
    assert "if not job.premium_manifest_fingerprint" in source
    assert "claim_job(" in source
    assert "with_for_update(skip_locked=True)" in source
    assert "await session.commit()" in source


def test_paid_dispatch_rechecks_live_approvals_and_identity():
    source = inspect.getsource(fence_premium_illustration_dispatch)
    for required in (
        "job.lease_token != token",
        "job.provider_dispatched_at is not None",
        "manifest.fingerprint != job.premium_manifest_fingerprint",
        "require_book_art_ready(draft)",
        "require_premium_batch_ready(",
        "current_fingerprint != job.premium_story_fingerprint",
        "consent_allows_image_ai(",
    ):
        assert required in source


def test_paid_dispatch_fence_commits_before_returning_job():
    source = inspect.getsource(fence_premium_illustration_dispatch)
    assert source.index("await fence_worker_ai_effect(") < source.index(
        "job = job.model_copy(update={\"provider_dispatched_at\": now})"
    ) < source.index("await session.commit()")
    assert source.index("await session.commit()") < source.index("return job")


def test_paid_dispatch_locks_current_parental_consent_before_provider_fence():
    source = inspect.getsource(fence_premium_illustration_dispatch)
    assert "select(premium_photo_consents)" in source
    assert "premium_photo_consents.c.owner_id == owner_id" in source
    assert "premium_photo_consents.c.story_id == job.story_id" in source
    assert "premium_photo_consent_allows_transfer(" in source
    assert "configured_premium_photo_disclosure()" in source
    assert source.index("select(premium_photo_consents)") < source.index(
        "await fence_worker_ai_effect("
    )
    assert source.index("premium_photo_consent_allows_transfer(") < source.index(
        "await fence_worker_ai_effect("
    )


def test_cover_scope_filters_on_owner_story_and_cover_slot():
    source = inspect.getsource(claim_next_premium_illustration_job)
    assert "illustration_jobs.c.owner_id == owner_id" in source
    assert "illustration_jobs.c.story_id == story_id" in source
    assert 'illustration_jobs.c.scene_id == "premium-cover"' in source
    assert 'job.scene_id != "premium-cover"' in source
    assert "job.attempt != 0" in source


async def _seed_scope_jobs(engine):
    from datetime import UTC, datetime

    from sqlalchemy import insert

    from app.little_legend.illustration_queue_store import (
        IllustrationJob,
        illustration_jobs,
        illustration_metadata,
    )

    async with engine.begin() as conn:
        await conn.run_sync(illustration_metadata.create_all)
        for index, (owner, book, moment) in enumerate([
            (10, 2, "chapter-moment"),
            (11, 2, "premium-cover"),
            (10, 3, "premium-cover"),
            (10, 2, "premium-cover"),
        ]):
            job = IllustrationJob(
                job_id=f"lli_scope_{index}", story_id=book, owner_id=owner, scene_id=moment,
                expected_revision=1, estimated_cost_usd=0.2,
                premium_manifest_fingerprint="a" * 64, premium_story_fingerprint="b" * 64,
            )
            now = datetime.now(UTC)
            await conn.execute(insert(illustration_jobs).values(
                job_id=job.job_id, story_id=book, owner_id=owner, scene_id=moment,
                status=job.status.value, payload=job.model_dump_json(),
                created_at=now, updated_at=now,
            ))



@pytest.mark.asyncio
async def test_real_query_only_claims_requested_cover(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.little_legend import premium_dispatch_store as dispatch
    from app.little_legend.writer_queue import JobPolicy

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await _seed_scope_jobs(engine)
        monkeypatch.setattr(dispatch, "async_session_maker", async_sessionmaker(engine))
        claimed = await dispatch.claim_next_premium_illustration_job(
            policy=JobPolicy(max_attempts=1), cover_scope=(10, 2),
        )
        assert claimed is not None
        assert (claimed.job_id, claimed.scene_id) == ("lli_scope_3", "premium-cover")
        assert await dispatch.claim_next_premium_illustration_job(
            policy=JobPolicy(max_attempts=1), cover_scope=(10, 2),
        ) is None
    finally:
        await engine.dispose()
