from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend_illustrations as ui
from app.little_legend import (
    art_storage_config,
    illustration_queue_store,
    illustration_runner,
    pilot_illustration_runner,
)
from app.little_legend.image_ai_consent import ImageAIDisclosure
from app.little_legend.router import StoryDraft
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript
from app.little_legend.writer_queue import JobPolicy


@pytest.mark.asyncio
async def test_snapshot_and_claim_never_touch_a_different_book(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setattr(illustration_queue_store, "async_session_maker", async_sessionmaker(engine))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(illustration_queue_store.illustration_metadata.create_all)
            for story in (1, 2):
                job = illustration_queue_store.IllustrationJob(
                    job_id=f"lli_queued_{story}", story_id=story, owner_id=9,
                    scene_id="scene", expected_revision=1, estimated_cost_usd=0.12,
                )
                now = datetime.now(UTC)
                await conn.execute(insert(illustration_queue_store.illustration_jobs).values(
                    job_id=job.job_id, story_id=story, owner_id=9, scene_id="scene",
                    status=job.status.value, payload=job.model_dump_json(),
                    created_at=now, updated_at=now,
                ))
        snapshot = illustration_queue_store.snapshot_pilot_illustrations
        claim = illustration_queue_store.claim_next_illustration_job
        with pytest.raises(PermissionError):
            await snapshot(story_id=2, expected_count=2)
        assert await snapshot(story_id=2, expected_count=1) == ("lli_queued_2",)
        assert await claim(JobPolicy(), story_id=2, job_id="lli_queued_1") is None
        result = await claim(JobPolicy(), story_id=2, job_id="lli_queued_2")
        assert result.story_id == 2
        with pytest.raises(PermissionError):
            await snapshot(story_id=2, expected_count=1)
        assert await snapshot(story_id=1, expected_count=1) == ("lli_queued_1",)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_scoped_image_runner_stops_on_first_unknown_outcome(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    runner = pilot_illustration_runner
    assert await runner.run_pilot(story_id=2, count=4, execute=False) == ("dry_run", 0)
    with pytest.raises(PermissionError):
        await runner.run_pilot(story_id=2, count=5, execute=False)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    monkeypatch.setenv("LL_ILLUSTRATION_ENABLED", "true")
    monkeypatch.setattr(runner, "configured_image_ai_disclosure", lambda: ImageAIDisclosure(
        provider="OpenAI", legal_entity="Test", processing_countries="Test",
        retention_policy="Test", privacy_url="https://example.invalid", enabled=True,
    ))
    monkeypatch.setattr(art_storage_config, "configured_generated_art_store", MagicMock())
    snapshot = AsyncMock(return_value=("lli_first", "lli_second", "lli_third", "lli_fourth"))
    monkeypatch.setattr(illustration_queue_store, "snapshot_pilot_illustrations", snapshot)
    worker = AsyncMock(side_effect=[True, TimeoutError("unknown provider outcome")])
    monkeypatch.setattr(illustration_runner, "process_next_illustration", worker)
    client = MagicMock()
    monkeypatch.setattr("openai.AsyncOpenAI", client)
    assert await runner.run_pilot(story_id=2, count=4, execute=True) == ("stopped", 1)
    assert client.call_args.kwargs["max_retries"] == 0
    assert [call.kwargs["job_id"] for call in worker.await_args_list] == ["lli_first", "lli_second"]
    assert all(call.kwargs["story_id"] == 2 for call in worker.await_args_list)


@pytest.mark.asyncio
async def test_approved_art_screen_shows_configuration_blocker_without_launch(monkeypatch):
    graph = build_graph(["Герой нашёл поезд", "Знакомый сигнал вернул поезд домой"])
    draft = StoryDraft(
        hero="Мира", graph=graph,
        manuscript=StoryManuscript(hero_name="Мира", parent_approved=True, chapters=[
            ChapterDraft(scene_id=node.id, text="Проверочный текст.", approved=True)
            for node in graph.nodes
        ]),
    )
    monkeypatch.setattr(ui, "_load_owned", AsyncMock(return_value=draft))
    monkeypatch.setattr(ui, "list_owner_illustration_jobs", AsyncMock(return_value=[]))
    monkeypatch.setattr(ui, "configured_image_ai_disclosure", ImageAIDisclosure)
    callback = MagicMock()
    callback.data = "ll_art_ready:2"
    callback.message.chat.type = "private"
    callback.message.answer = AsyncMock()
    callback.answer = AsyncMock()
    await ui.show_art_readiness(callback)
    sent = callback.message.answer.await_args
    assert "Рукопись утверждена" in sent.args[0]
    assert "не настроена" in sent.args[0]
    assert all(not row[0].callback_data.startswith("ll_art_confirm:")
               for row in sent.kwargs["reply_markup"].inline_keyboard)


@pytest.mark.asyncio
async def test_preview_for_non_owner_does_not_access_private_storage(monkeypatch):
    load_story = AsyncMock(return_value=None)
    monkeypatch.setattr(ui, "_load_owned", load_story)
    storage = MagicMock()
    monkeypatch.setattr(ui, "configured_generated_art_store", storage)
    callback = MagicMock()
    callback.data = "ll_art_photo:2:1"
    callback.from_user.id = 99
    callback.message.chat.type = "private"
    callback.answer = AsyncMock()
    await ui.read_saved_art(callback)
    load_story.assert_awaited_once_with(2, 99)
    storage.assert_not_called()
    assert callback.answer.await_args.kwargs["show_alert"] is True


@pytest.mark.asyncio
async def test_stale_image_notice_cannot_record_consent(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(ui, "async_session_maker", db)
    monkeypatch.setattr(ui, "configured_image_ai_disclosure", lambda: ImageAIDisclosure(
        provider="OpenAI", legal_entity="Test", processing_countries="Test",
        retention_policy="Updated", privacy_url="https://example.invalid", enabled=True,
    ))
    callback = MagicMock()
    callback.data = "ll_art_accept:2:stale"
    callback.message.chat.type = "private"
    callback.answer = AsyncMock()
    await ui.accept_art_notice(callback)
    db.assert_not_called()
    assert "изменились" in callback.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_cover_claim_is_scoped_and_ordered_first(monkeypatch):
    from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setattr(illustration_queue_store, "async_session_maker", async_sessionmaker(engine))
    now = datetime.now(UTC)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(illustration_queue_store.illustration_metadata.create_all)
            for name, scene in [("lli_chapter", "scene"), ("lli_z_cover", PILOT_COVER_SCENE_ID)]:
                job = illustration_queue_store.IllustrationJob(
                    job_id=name, story_id=2, owner_id=9,
                    scene_id=scene, expected_revision=1, estimated_cost_usd=0.12,
                )
                await conn.execute(insert(illustration_queue_store.illustration_jobs).values(
                    job_id=job.job_id, story_id=2, owner_id=9, scene_id=scene,
                    status=job.status.value, payload=job.model_dump_json(),
                    created_at=now, updated_at=now,
                ))
        snapshot = illustration_queue_store.snapshot_pilot_illustrations
        with pytest.raises(PermissionError, match="cover"):
            await snapshot(story_id=2, expected_count=2)
        assert await snapshot(
            story_id=2, expected_count=2, require_cover=True,
        ) == ("lli_z_cover", "lli_chapter")
        assert (await illustration_queue_store.claim_next_illustration_job(JobPolicy())).scene_id == "scene"
        assert await illustration_queue_store.claim_next_illustration_job(JobPolicy()) is None
    finally:
        await engine.dispose()


def test_cover_preview_renders_cyrillic_title_without_editing_original():
    from io import BytesIO

    from PIL import Image

    from app.little_legend.pilot_cover import typeset_cover

    original = BytesIO()
    Image.new("RGB", (480, 720), (75, 120, 162)).save(original, format="JPEG")
    output = typeset_cover(original.getvalue(), "Мира и тайна красного поезда")
    assert output != original.getvalue()
    assert Image.open(BytesIO(output)).size == (480, 720)


@pytest.mark.asyncio
@pytest.mark.parametrize("dispatched", [False, True])
async def test_recovery_only_requeues_expired_undispatched_cover(monkeypatch, dispatched):
    from datetime import timedelta

    from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID
    from app.little_legend.writer_queue import JobStatus

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setattr(illustration_queue_store, "async_session_maker", async_sessionmaker(engine))
    now = datetime.now(UTC)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(illustration_queue_store.illustration_metadata.create_all)
            for index, scene in enumerate(["scene", PILOT_COVER_SCENE_ID]):
                job = illustration_queue_store.IllustrationJob(
                    job_id=f"lli_recovery_{index}", story_id=2, owner_id=9,
                    scene_id=scene, expected_revision=1, estimated_cost_usd=0.12,
                    status=JobStatus.RUNNING if index else JobStatus.QUEUED,
                    attempt=1 if index else 0,
                    lease_token="x" * 32 if index else None,
                    lease_expires_at=now - timedelta(seconds=1) if index else None,
                    provider_dispatched_at=now - timedelta(minutes=2)
                    if index and dispatched else None,
                )
                await conn.execute(insert(illustration_queue_store.illustration_jobs).values(
                    job_id=job.job_id, story_id=2, owner_id=9, scene_id=scene,
                    status=job.status.value, payload=job.model_dump_json(),
                    created_at=now, updated_at=now,
                ))
        if dispatched:
            with pytest.raises(PermissionError, match="possibly billable"):
                await illustration_queue_store.recover_undispatched_pilot_cover(
                    story_id=2, chapter_count=1,
                )
        else:
            assert await illustration_queue_store.recover_undispatched_pilot_cover(
                story_id=2, chapter_count=1,
            ) is True
            assert await illustration_queue_store.snapshot_pilot_illustrations(
                story_id=2, expected_count=2, require_cover=True,
            ) == ("lli_recovery_1", "lli_recovery_0")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cover_uses_cover_identity_and_passes_real_worker_guard(monkeypatch):
    from datetime import timedelta
    from io import BytesIO

    from PIL import Image

    from app.little_legend.image_ai_consent import accept_image_ai_consent
    from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID
    from app.little_legend.writer_queue import JobStatus

    graph = build_graph(["Мира находит красный поезд", "Поезд возвращается домой"])
    disclosure = ImageAIDisclosure(
        provider="OpenAI", legal_entity="Test", processing_countries="Test",
        retention_policy="Test", privacy_url="https://example.invalid", enabled=True,
    )
    draft = StoryDraft(
        hero="Мира", graph=graph,
        image_ai_consent=accept_image_ai_consent(
            provider=disclosure.provider, notice=disclosure.notice(),
            terms_accepted=True, disclosure=disclosure,
        ),
        manuscript=StoryManuscript(hero_name="Мира", parent_approved=True, chapters=[
            ChapterDraft(scene_id=node.id, text="Текст.", approved=True)
            for node in graph.nodes
        ]),
    )
    job = illustration_queue_store.IllustrationJob(
        job_id="lli_cover_test", story_id=2, owner_id=9,
        scene_id=PILOT_COVER_SCENE_ID, expected_revision=1, estimated_cost_usd=0.24,
        status=JobStatus.RUNNING, attempt=1, lease_token="x" * 32,
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=3),
    )
    session = MagicMock()
    session.__aenter__.return_value.execute = AsyncMock(
        return_value=MagicMock(scalar_one_or_none=lambda: draft.model_dump_json()),
    )
    monkeypatch.setattr(illustration_runner, "async_session_maker", lambda: session)
    monkeypatch.setattr(illustration_runner, "claim_next_illustration_job", AsyncMock(return_value=job))
    monkeypatch.setattr(illustration_runner, "configured_image_ai_disclosure", lambda: disclosure)
    fence = AsyncMock()
    monkeypatch.setattr(illustration_runner, "fence_illustration_dispatch", fence)
    complete = AsyncMock()
    monkeypatch.setattr(illustration_runner, "complete_illustration_job", complete)
    monkeypatch.delenv("LITTLE_LEGEND_S3_BUCKET", raising=False)
    data = BytesIO()
    Image.new("RGB", (320, 480), "green").save(data, format="PNG")

    class Provider:
        async def generate_scene(self, *, scene, **kwargs):
            assert scene.id == PILOT_COVER_SCENE_ID
            assert "Portrait front cover" in scene.summary
            fence.assert_awaited_once()
            return data.getvalue()

    store = MagicMock()
    assert await illustration_runner.process_next_illustration(
        illustrator=Provider(), store=store, story_id=2, job_id=job.job_id,
    )
    store.put.assert_called_once()
    complete.assert_awaited_once()


@pytest.mark.asyncio
async def test_five_chapter_preflight_checks_scope_without_constructing_provider(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    monkeypatch.setenv("LL_ILLUSTRATION_ENABLED", "true")
    runner = pilot_illustration_runner
    monkeypatch.setattr(runner, "configured_image_ai_disclosure", lambda: ImageAIDisclosure(
        provider="OpenAI", legal_entity="Test", processing_countries="Test",
        retention_policy="Test", privacy_url="https://example.invalid", enabled=True,
    ))
    client = MagicMock()
    monkeypatch.setattr("openai.AsyncOpenAI", client)
    store = MagicMock()
    monkeypatch.setattr(art_storage_config, "configured_generated_art_store", lambda: store)
    jobs = tuple(f"test-chapter-{n}" for n in range(1, 6))
    snapshot = AsyncMock(return_value=jobs)
    monkeypatch.setattr(illustration_queue_store, "snapshot_pilot_illustrations", snapshot)
    check_budget = AsyncMock()
    monkeypatch.setattr(runner, "_check_budget", check_budget)
    assert await runner.run_pilot(
        story_id=6, count=5, execute=False, preflight=True, max_estimated_micro_usd=600_000,
    ) == ("preflight_ok", 5)
    snapshot.assert_awaited_once_with(story_id=6, expected_count=5)
    check_budget.assert_awaited_once_with(6, jobs, 600_000)
    store.verify_bucket_access.assert_called_once()
    client.assert_not_called()
    with pytest.raises(PermissionError):
        await runner.run_pilot(
            story_id=6, count=5, execute=True, with_cover=True, max_estimated_micro_usd=600_000,
        )


@pytest.mark.asyncio
async def test_illustration_refresh_shows_status_and_does_not_send_a_new_message(monkeypatch):
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("LL_PILOT_COVER_STORY_ID", "2")
    graph = build_graph(["Сказка", "Развязка"])
    draft = StoryDraft(
        hero="Мира", graph=graph,
        manuscript=StoryManuscript(hero_name="Мира", parent_approved=True, chapters=[
            ChapterDraft(scene_id=node.id, text="Утверждённый текст.", approved=True)
            for node in graph.nodes
        ]),
    )
    monkeypatch.setattr(ui, "_load_owned", AsyncMock(return_value=draft))
    jobs = [illustration_queue_store.IllustrationJob(
        job_id=f"lli_test_{node.order}", story_id=6, owner_id=99, scene_id=node.id,
        expected_revision=1, estimated_cost_usd=0.12,
    ) for node in graph.nodes]
    monkeypatch.setattr(ui, "list_owner_illustration_jobs", AsyncMock(return_value=jobs))
    callback = MagicMock()
    callback.data, callback.from_user.id = "ll_art_status:6", 99
    callback.message.chat.type, callback.message.chat.id = "private", 99
    callback.message.edit_text, callback.message.answer, callback.answer = AsyncMock(), AsyncMock(), AsyncMock()
    await ui.show_art_readiness(callback)
    text = callback.message.edit_text.await_args.args[0]
    assert "0 из 2" in text and "ждут запуска" in text
    markup = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert [row[0].callback_data for row in markup.inline_keyboard] == ["ll_art_status:6"]
    callback.message.answer.assert_not_called()


@pytest.mark.asyncio
async def test_budget_preflight_reads_committed_draft_without_claiming_jobs(monkeypatch):
    from sqlalchemy import MetaData, select, update

    from app.database import session as database
    from app.little_legend.book_budget_store import book_budgets
    from app.little_legend.image_ai_consent import accept_image_ai_consent
    from app.little_legend.router import stories
    from app.little_legend.story_budget_provision import provision_story_budget

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(database, "async_session_maker", factory)
    disclosure = ImageAIDisclosure(
        provider="OpenAI", legal_entity="Test", processing_countries="Test",
        retention_policy="Test", privacy_url="https://example.invalid", enabled=True,
    )
    monkeypatch.setattr(pilot_illustration_runner, "configured_image_ai_disclosure", lambda: disclosure)
    graph = build_graph([f"Сцена {k}" for k in range(1, 6)])
    draft = StoryDraft(
        title="Мира", hero="Мира", graph=graph,
        image_ai_consent=accept_image_ai_consent(
            provider=disclosure.provider, notice=disclosure.notice(), terms_accepted=True, disclosure=disclosure,
        ),
        manuscript=StoryManuscript(hero_name="Мира", parent_approved=True, chapters=[
            ChapterDraft(scene_id=node.id, text="Утверждённая глава.", approved=True)
            for node in graph.nodes
        ]),
    )
    metadata = MetaData()
    for table in (stories, illustration_queue_store.illustration_jobs, book_budgets):
        table.to_metadata(metadata)
    queue = illustration_queue_store.illustration_jobs
    try:
        async with engine.begin() as conn:
            await conn.run_sync(metadata.create_all)
        now = datetime.now(UTC)
        async with factory() as session:
            await session.execute(insert(stories).values(
                id=6, owner_id=42, title=draft.title, hero=draft.hero, data=draft.model_dump_json(),
                updated_at=now,
            ))
            await provision_story_budget(session, story_id=6, owner_id=42, limit_micro_usd=700_000)
            jobs = [illustration_queue_store.IllustrationJob(
                job_id=f"test-scene-{node.order}", owner_id=42, story_id=6,
                scene_id=node.id, expected_revision=1, estimated_cost_usd=0.12,
            ) for node in graph.nodes]
            for job in jobs:
                await session.execute(insert(queue).values(
                    job_id=job.job_id, story_id=6, owner_id=42, scene_id=job.scene_id,
                    status="queued", payload=job.model_dump_json(), created_at=now, updated_at=now,
                ))
            await session.commit()
        ids = tuple(job.job_id for job in jobs)
        await pilot_illustration_runner._check_budget(6, ids, 600_000)
        with pytest.raises(PermissionError, match="approved reservation"):
            await pilot_illustration_runner._check_budget(6, ids, 599_999)
        with pytest.raises(PermissionError, match="fresh, complete and current"):
            await pilot_illustration_runner._check_budget(6, ids[:-1], 600_000)
        async with factory() as session:
            assert (await session.scalars(select(queue.c.status))).all() == ["queued"] * 5
            await session.execute(update(book_budgets).values(held_micro_usd=200_000))
            await session.commit()
        with pytest.raises(PermissionError, match="remaining budget"):
            await pilot_illustration_runner._check_budget(6, ids, 600_000)
    finally:
        await engine.dispose()
