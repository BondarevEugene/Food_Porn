import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import MetaData, insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.little_legend import production_effect_ledger as ledger
from app.little_legend.pilot_pdf_delivery import (
    dispatch_pilot_pdf,
    get_pilot_delivery,
    pilot_delivery_identity,
)
from app.little_legend.router import stories


@pytest.fixture
async def pilot(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'telegram.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    metadata = MetaData()
    child = stories.to_metadata(metadata)
    ledger.production_effects.to_metadata(metadata)
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
        from datetime import UTC, datetime

        await conn.execute(insert(child).values(
            id=2, owner_id=9, title="Test", hero="Test", data="{}", updated_at=datetime.now(UTC),
        ))
    monkeypatch.setattr(ledger, "async_session_maker", factory)
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_once_across_concurrent_attempts_and_fresh_sessions(pilot):
    upload = AsyncMock(return_value=555)
    kwargs = {"story_id": 2, "owner_id": 9, "send": upload}
    result = await asyncio.gather(dispatch_pilot_pdf(**kwargs), dispatch_pilot_pdf(**kwargs))
    assert ledger.EffectStatus.CONFIRMED in result
    assert await dispatch_pilot_pdf(**kwargs) == ledger.EffectStatus.CONFIRMED
    upload.assert_awaited_once()
    current = await get_pilot_delivery(story_id=2, owner_id=9)
    assert current.provider_reference == "555"


@pytest.mark.asyncio
async def test_timeout_blocks_repeat_even_with_a_fresh_request(pilot):
    failing = AsyncMock(side_effect=TimeoutError)
    later = AsyncMock(return_value=555)
    assert await dispatch_pilot_pdf(owner_id=9, story_id=2, send=failing) == ledger.EffectStatus.UNCERTAIN
    assert await dispatch_pilot_pdf(owner_id=9, story_id=2, send=later) == ledger.EffectStatus.UNCERTAIN
    later.assert_not_called()


@pytest.mark.asyncio
async def test_can_resume_only_before_dispatch(pilot):
    identity = pilot_delivery_identity(owner_id=9, story_id=2)
    await ledger.reserve_effect(**identity)
    upload = AsyncMock(return_value=567)
    assert await dispatch_pilot_pdf(owner_id=9, story_id=2, send=upload) == ledger.EffectStatus.CONFIRMED
    stranger = AsyncMock()
    with pytest.raises(PermissionError):
        await dispatch_pilot_pdf(owner_id=10, story_id=2, send=stranger)
    stranger.assert_not_called()


@pytest.mark.asyncio
async def test_crash_after_durable_dispatch_is_never_replayed(pilot):
    identity = pilot_delivery_identity(owner_id=9, story_id=2)
    await ledger.reserve_effect(**identity)
    await ledger.transition_effect(
        effect_key=identity["effect_key"], owner_id=9, story_id=2,
        expected_status=ledger.EffectStatus.RESERVED, next_status=ledger.EffectStatus.DISPATCHED,
    )
    upload = AsyncMock()
    assert await dispatch_pilot_pdf(owner_id=9, story_id=2, send=upload) == ledger.EffectStatus.DISPATCHED
    upload.assert_not_called()
