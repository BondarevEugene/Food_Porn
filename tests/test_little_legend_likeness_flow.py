"""Production branch exercised through local DB and a provider double."""
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.little_legend import illustration_queue_store as queue
from app.little_legend import likeness_flow as flow
from app.little_legend import premium_dispatch_store as dispatch
from app.little_legend import router as studio
from app.little_legend.generated_art_store import illustration_key
from app.little_legend.illustration_provider_receipts import IllustrationProviderResult
from app.little_legend.image_ai_consent import ImageAIDisclosure, accept_image_ai_consent
from app.little_legend.likeness_review import COVER, art_digest
from app.little_legend.neon_photo_vault import photo_assets, photo_metadata
from app.little_legend.neon_premium_photo_consent import (
    NeonPremiumPhotoConsentRepository,
    premium_photo_consents,
)
from app.little_legend.neon_premium_photo_consent import (
    metadata as consent_metadata,
)
from app.little_legend.premium_image_runner import run_restored_premium_image_job
from app.little_legend.premium_photo_consent import configured_premium_photo_disclosure
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript
from app.little_legend.writer_queue import JobPolicy, JobStatus


def jpeg(color):
    out = BytesIO()
    Image.new("RGB", (160, 120), color).save(out, "JPEG")
    return out.getvalue()


class MemoryArt:
    def __init__(self):
        self.images = {}

    def get(self, *, key):
        return self.images[key]

    def put(self, *, key, data, content_type):
        self.images[key] = data


@pytest.fixture
async def db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    for module in (queue, studio, dispatch):
        monkeypatch.setattr(module, "async_session_maker", factory)
    monkeypatch.setenv("LL_HERO_LIKENESS_ENABLED", "true")
    monkeypatch.setenv("LL_HERO_PHOTO_CONTROLS_VERIFIED", "true")
    monkeypatch.setenv("LL_HERO_IMAGE_UNIT_USD", "0.05")
    monkeypatch.setenv("LL_HERO_BOOK_BUDGET_USD", "0.20")
    for preset in ("LL_PREMIUM_PHOTO_AI", "LL_IMAGE_AI"):
        for key, value in {
            "CONSENT_ENABLED": "true", "PROVIDER": "Fake", "LEGAL_ENTITY": "Test",
            "COUNTRIES": "Test", "RETENTION": "Test", "PRIVACY_URL": "https://example.invalid",
        }.items():
            monkeypatch.setenv(f"{preset}_{key}", value)
    image_disclosure = ImageAIDisclosure(
        provider="Fake", legal_entity="Test", processing_countries="Test",
        retention_policy="Test", privacy_url="https://example.invalid", enabled=True,
    )
    graph = build_graph(["Мира нашла карту"])
    draft = studio.StoryDraft(
        graph=graph, hero="Мира", genre="Сказка",
        manuscript=StoryManuscript(
            hero_name="Мира", parent_approved=True, chapters=[ChapterDraft(
                scene_id=graph.nodes[0].id, text="Мира нашла карту.", approved=True, revision=1,
            )],
        ),
        image_ai_consent=accept_image_ai_consent(
            provider="Fake", notice=image_disclosure.notice(), terms_accepted=True, disclosure=image_disclosure,
        ),
    )
    now = datetime.now(UTC)
    async with engine.begin() as connection:
        for metadata in (studio.metadata, queue.illustration_metadata, consent_metadata, photo_metadata):
            await connection.run_sync(metadata.create_all)
        await connection.execute(insert(studio.stories).values(
            id=1, owner_id=42, title=draft.title, hero=draft.hero, data=draft.model_dump_json(), updated_at=now,
        ))
        await connection.execute(insert(premium_photo_consents).values(
            owner_id=42, story_id=1, provider="Fake", accepted_at=now,
            notice_snapshot=configured_premium_photo_disclosure().notice(),
        ))
        await connection.execute(insert(photo_assets).values(
            asset_id="fake-portrait", story_id=1, owner_id=42, object_key="fake-key",
            state="stored", created_at=now, expires_at=now + timedelta(days=1),
        ))
    monkeypatch.setattr(flow, "NeonPremiumPhotoConsentRepository",
                        lambda: NeonPremiumPhotoConsentRepository(factory))
    from app.little_legend import neon_photo_vault

    monkeypatch.setattr(neon_photo_vault, "async_session_maker", factory)
    store = MemoryArt()
    monkeypatch.setattr(flow, "configured_generated_art_store", lambda: store)
    try:
        yield factory, store
    finally:
        await engine.dispose()


async def finished_preview(factory, store, cover_id, colour):
    jobs = await queue.list_owner_illustration_jobs(story_id=1, owner_id=42)
    cover = next(job for job in jobs if job.job_id == cover_id)
    cover = cover.model_copy(update={"status": JobStatus.COMPLETED})
    async with factory.begin() as session:
        await session.execute(update(queue.illustration_jobs).where(
            queue.illustration_jobs.c.job_id == cover_id,
        ).values(status="completed", payload=cover.model_dump_json()))
    data = jpeg(colour)
    store.images[illustration_key(owner_id=42, story_id=1, job_id=cover_id)] = data
    return cover, data


@pytest.mark.asyncio
async def test_cover_only_then_reject_retry_and_approve_once(db):
    factory, store = db
    ids = await flow.queue_likeness_preview(story_id=1, owner_id=42)
    assert len(ids) == 1
    assert await flow.queue_likeness_preview(story_id=1, owner_id=42) == ids
    with pytest.raises(HTTPException) as denied:
        await flow.queue_likeness_preview(story_id=1, owner_id=43)
    assert denied.value.status_code == 404
    only = await queue.list_owner_illustration_jobs(story_id=1, owner_id=42)
    assert [job.scene_id for job in only] == [COVER]
    with pytest.raises(PermissionError):
        await flow.decide_likeness_cover(cover=only[0], version="fake", reject=False)
    first, data = await finished_preview(factory, store, ids[0], "blue")
    await flow.decide_likeness_cover(cover=first, version=flow.decision_token(first, data), reject=True)
    assert await queue.list_owner_illustration_jobs(story_id=1, owner_id=42) == []
    ids2 = await flow.queue_likeness_preview(story_id=1, owner_id=42)
    second, new_data = await finished_preview(factory, store, ids2[0], "blue")
    assert new_data == data and ids2 != ids  # New job cannot inherit an old approval, even for identical bytes.
    with pytest.raises(PermissionError):
        await flow.decide_likeness_cover(cover=second, version=flow.decision_token(first, data), reject=False)
    version = flow.decision_token(second, new_data)
    queued = await flow.decide_likeness_cover(cover=second, version=version, reject=False)
    assert len(queued) == 3
    assert await flow.decide_likeness_cover(cover=second, version=version, reject=False) == queued
    jobs = await queue.list_owner_illustration_jobs(story_id=1, owner_id=42)
    assert {job.likeness_cover_job_id for job in jobs if job.scene_id != COVER} == {second.job_id}
    assert {job.likeness_digest for job in jobs} == {art_digest(new_data)}
    async with factory() as session:
        assert len((await session.execute(select(queue.illustration_jobs))).all()) == 4


@pytest.mark.asyncio
async def test_series_provider_gets_approved_art_not_original_photo(db):
    factory, store = db
    (cover_id,) = await flow.queue_likeness_preview(story_id=1, owner_id=42)
    cover, data = await finished_preview(factory, store, cover_id, "blue")
    await flow.decide_likeness_cover(cover=cover, version=flow.decision_token(cover, data), reject=False)
    job = await dispatch.claim_next_premium_illustration_job(policy=JobPolicy())
    assert job and job.scene_id != COVER
    photo_reader = AsyncMock()
    provider = AsyncMock()
    provider.generate_premium_image.return_value = IllustrationProviderResult(image=jpeg("red"))
    fenced = job.model_copy(update={"provider_dispatched_at": datetime.now(UTC)})
    await run_restored_premium_image_job(
        job=job, provider=provider, reference_reader=photo_reader, store=store,
        policy=JobPolicy(), fence_dispatch=AsyncMock(return_value=fenced), complete_job=AsyncMock(),
    )
    photo_reader.read_reference.assert_not_called()
    ref = provider.generate_premium_image.await_args.kwargs["reference"]
    assert ref.approved_illustration and ref.image_jpeg == data
    store.images[illustration_key(owner_id=42, story_id=1, job_id=cover_id)] = jpeg("green")
    provider.reset_mock()
    with pytest.raises(PermissionError, match="changed"):
        await run_restored_premium_image_job(
            job=job, provider=provider, reference_reader=photo_reader, store=store,
            policy=JobPolicy(), fence_dispatch=AsyncMock(), complete_job=AsyncMock(),
        )
    provider.generate_premium_image.assert_not_awaited()


@pytest.mark.asyncio
async def test_withdrawal_blocks_series_approval_and_dispatch(db):
    factory, store = db
    (cover_id,) = await flow.queue_likeness_preview(story_id=1, owner_id=42)
    cover, data = await finished_preview(factory, store, cover_id, "blue")
    version = flow.decision_token(cover, data)
    async with factory.begin() as session:
        await session.execute(update(premium_photo_consents).values(withdrawn_at=datetime.now(UTC)))
    with pytest.raises(PermissionError, match="withdrawn"):
        await flow.decide_likeness_cover(cover=cover, version=version, reject=False)
    assert len(await queue.list_owner_illustration_jobs(story_id=1, owner_id=42)) == 1


@pytest.mark.asyncio
async def test_review_screen_sends_only_current_owner_approved_scope(db):
    from unittest.mock import MagicMock

    from app.bot.handlers.little_legend_likeness import likeness_screen

    factory, store = db
    (cover_id,) = await flow.queue_likeness_preview(story_id=1, owner_id=42)
    cover, data = await finished_preview(factory, store, cover_id, "blue")
    callback = MagicMock()
    callback.data = "lh_show:1"
    callback.message.chat.type = "private"
    callback.message.chat.id = 43
    callback.from_user.id = 43
    callback.message.answer_photo = AsyncMock()
    callback.message.answer = AsyncMock()
    callback.answer = AsyncMock()
    await likeness_screen(callback)
    callback.message.answer_photo.assert_not_called()
    callback.message.chat.id = 42
    callback.from_user.id = 42
    await likeness_screen(callback)
    send = callback.message.answer_photo.await_args
    assert send.kwargs["protect_content"]
    buttons = send.kwargs["reply_markup"].inline_keyboard
    token = flow.decision_token(cover, data)
    assert [row[0].callback_data for row in buttons] == [f"lh_yes:1:{token}", f"lh_no:1:{token}"]
    assert len(await queue.list_owner_illustration_jobs(story_id=1, owner_id=42)) == 1
