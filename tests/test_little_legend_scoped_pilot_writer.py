"""Pilot writer claims only one fresh job for the explicitly chosen chapter."""
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import MetaData, insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.little_legend import writer_queue_store as store
from app.little_legend import writer_runner as runner
from app.little_legend.router import stories
from app.little_legend.writer_queue import JobPolicy, JobStatus, WriterJob


@pytest.mark.asyncio
async def test_scoped_claim_ignores_older_book_and_never_claims_another_scene(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'writer.db'}")
    schema = MetaData()
    for table in (stories, store.writer_jobs):
        table.to_metadata(schema)
    now = datetime.now(UTC)
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(store, "async_session_maker", factory)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(schema.create_all)
        async with factory.begin() as s:
            for story in (3, 4):
                await s.execute(insert(stories).values(
                    id=story, owner_id=9, title="Fixture", hero="Fixture", data="{}", updated_at=now,
                ))
            for i, (story, scene) in enumerate([(3, "first"), (4, "first"), (4, "second")]):
                job = WriterJob(
                    job_id=f"fixture_{i}", story_id=story, owner_id=9, scene_id=scene,
                    expected_revision=0, estimated_cost_usd=0.05,
                )
                await s.execute(insert(store.writer_jobs).values(
                    job_id=job.job_id, story_id=story, owner_id=9, status=job.status,
                    payload=job.model_dump_json(), created_at=now + timedelta(seconds=i), updated_at=now,
                ))
        claim = await store.claim_next_writer_job(JobPolicy(), story_id=4, scene_id="first")
        assert claim is not None and claim.job_id == "fixture_1"
        assert claim.status == JobStatus.RUNNING
        assert await store.claim_next_writer_job(JobPolicy(), story_id=4, scene_id="first") is None
        assert await store.claim_next_writer_job(JobPolicy(), story_id=4, scene_id="absent") is None
        async with factory.begin() as s:
            states = dict((await s.execute(select(store.writer_jobs.c.job_id, store.writer_jobs.c.status))).all())
            assert states == {"fixture_0": "queued", "fixture_1": "running", "fixture_2": "queued"}
    finally:
        await engine.dispose()


def test_pilot_cannot_execute_unscoped(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    with pytest.raises(SystemExit) as exc:
        runner.main(["--execute"])
    assert exc.value.code == 2


def test_pilot_argv_calls_only_targeted_worker_after_explicit_execute(monkeypatch, capsys):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("LL_WRITER_ENABLED", "true")
    monkeypatch.setenv("LL_TEXT_AI_CONSENT_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    worker = AsyncMock(return_value={"status": "completed", "text": "PRIVATE PROSE"})
    monkeypatch.setattr(runner, "execute_one_job", worker)
    assert runner.main(["--story-id", "4", "--chapter", "1"]) == 0
    worker.assert_not_awaited()
    assert runner.main(["--execute", "--story-id", "4", "--chapter", "1"]) == 0
    worker.assert_awaited_once_with(story_id=4, chapter=1)
    assert "PRIVATE PROSE" not in capsys.readouterr().out
