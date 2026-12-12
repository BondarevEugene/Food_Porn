"""Exercise real PostgreSQL draft moves and per-owner locks on the migrated schema."""
import asyncio
import os

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.little_legend import pilot_intake


@pytest.mark.asyncio
async def test_two_starts_preserve_one_draft_and_never_change_its_answers():
    dsn = os.getenv("FOOD_PORN_PILOT_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires isolated PostgreSQL migration-smoke database")
    url = make_url(dsn)
    assert url.database == "food_porn_ci" and url.host == "127.0.0.1"
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine)
    owner = 2304001
    old = pilot_intake.Intake(mode="original", step="idea", hero="Мира")
    new = pilot_intake.Intake(mode="classic", step="source")

    async def start():
        async with factory.begin() as session:
            await pilot_intake.park_active(session, owner)

    try:
        async with factory.begin() as session:
            key, _ = await pilot_intake.open_intake(session, owner, old)
        await asyncio.wait_for(asyncio.gather(start(), start()), timeout=15)
        async with factory.begin() as session:
            assert await pilot_intake.load(session, owner) is None
            assert await pilot_intake.list_drafts(session, owner) == [(key, old)]
            other_key, other = await pilot_intake.open_intake(session, owner, new)
            assert other == new and key != other_key
        async with factory.begin() as session:
            assert await pilot_intake.activate_draft(session, owner + 1, key) is None
            renewed_key, renewed = await pilot_intake.activate_draft(session, owner, key)
            assert renewed == old and renewed_key != key
            assert (other_key, new) in await pilot_intake.list_drafts(session, owner)
    finally:
        await engine.dispose()
