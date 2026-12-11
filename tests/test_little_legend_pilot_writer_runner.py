from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.little_legend import pilot_writer_runner, sketch_worker, writer_queue_store
from app.little_legend.text_ai_disclosure import TextAIProviderDisclosure
from app.little_legend.writer_queue import JobPolicy, WriterJob


@pytest.mark.asyncio
async def test_pilot_queue_never_claims_a_different_story(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine)
    monkeypatch.setattr(writer_queue_store, "async_session_maker", sessions)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(writer_queue_store.queue_metadata.create_all)
            for story in (1, 2, 3):
                job = WriterJob(
                    job_id=f"queued_job_{story}", story_id=story, owner_id=99,
                    scene_id="one", expected_revision=0, estimated_cost_usd=0.05,
                )
                now = datetime.now(UTC)
                await conn.execute(insert(writer_queue_store.writer_jobs).values(
                    job_id=job.job_id, story_id=story, owner_id=99,
                    status=job.status.value, payload=job.model_dump_json(),
                    created_at=now, updated_at=now,
                ))
        snapshot = writer_queue_store.snapshot_fresh_writer_jobs
        claim = writer_queue_store.claim_next_writer_job
        assert await snapshot(story_id=2, max_jobs=8) == ("queued_job_2",)
        assert await claim(JobPolicy(), story_id=2, job_id="queued_job_1") is None
        result = await claim(JobPolicy(), story_id=2, job_id="queued_job_2")
        assert result.story_id == 2
        assert await claim(JobPolicy(), story_id=2, job_id="queued_job_2") is None
        with pytest.raises(ValueError, match="active"):
            await snapshot(story_id=2, max_jobs=8)
        assert await snapshot(story_id=1, max_jobs=8) == ("queued_job_1",)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_pilot_stops_at_first_ambiguous_response(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("LL_WRITER_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("LL_TEXT_AI_CONSENT_ENABLED", "true")
    monkeypatch.setattr(
        pilot_writer_runner, "configured_text_ai_disclosure",
        lambda: TextAIProviderDisclosure(
            provider="OpenAI", legal_entity="dummy", processing_countries="dummy",
            retention_policy="dummy", privacy_url="https://example.invalid", enabled=True,
        ),
    )
    snapshot = AsyncMock(return_value=("chapter_1", "chapter_2", "chapter_3"))
    monkeypatch.setattr(writer_queue_store, "snapshot_fresh_writer_jobs", snapshot)
    worker = AsyncMock(side_effect=[{"status": "completed"}, {"status": "manual_review"}])
    monkeypatch.setattr(sketch_worker, "run_one_writer_job", worker)
    client = MagicMock()
    monkeypatch.setattr("openai.AsyncOpenAI", client)
    assert await pilot_writer_runner.run_pilot(
        story_id=2, max_chapters=3, execute=True,
    ) == ("stopped", 1)
    snapshot.assert_awaited_once_with(story_id=2, max_jobs=3)
    assert client.call_args.kwargs["max_retries"] == 0
    assert [call.kwargs for call in worker.await_args_list] == [
        {"story_id": 2, "job_id": "chapter_1"},
        {"story_id": 2, "job_id": "chapter_2"},
    ]


def test_pilot_cli_dry_and_fail_closed(monkeypatch, capsys):
    monkeypatch.setenv("APP_ENV", "pilot")
    args = ["--story-id", "2", "--max-chapters", "8"]
    assert pilot_writer_runner.main(args) == 0
    assert "dry_run" in capsys.readouterr().out
    assert pilot_writer_runner.main(["--story-id", "2", "--max-chapters", "9"]) == 1
    monkeypatch.setenv("APP_ENV", "production")
    assert pilot_writer_runner.main(args + ["--execute"]) == 1
