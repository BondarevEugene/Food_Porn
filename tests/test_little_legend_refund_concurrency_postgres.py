"""CI-only proof of the row lock used by the merchant refund journal."""
import asyncio
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import insert, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.models import WayForPayPayment
from app.little_legend.order_quotes import order_quotes
from app.little_legend.refund_journal import (
    RefundJournalError,
    append_refund_observation,
    refund_entries,
)
from app.little_legend.router import stories


@pytest.mark.asyncio
async def test_refund_totals_are_serialized_on_postgresql():
    dsn = os.getenv("FOOD_PORN_REFUND_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires isolated PostgreSQL migration-smoke database")
    url = make_url(dsn)
    assert url.database == "food_porn_ci" and url.host == "127.0.0.1"
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)
    nonce = uuid.uuid4().hex
    try:
        async with factory.begin() as session:
            story_id = (await session.execute(insert(stories).values(
                owner_id=99, title="Fixture", hero="Fixture", data="{}", updated_at=now,
            ).returning(stories.c.id))).scalar_one()
            quote_id = (await session.execute(insert(order_quotes).values(
                story_id=story_id, owner_id=99, edition="digital", currency="UAH",
                price_minor=12000, status="quoted", created_at=now,
            ).returning(order_quotes.c.id))).scalar_one()
            payment = WayForPayPayment(
                telegram_user_id=99, product="little_legend", reference_id=str(quote_id),
                order_reference=f"fixture-{nonce}", checkout_token=f"fixture-{nonce}",
                amount=Decimal("120"), currency="UAH", description="Fixture",
                status="approved", test_mode=False, grants_entitlement=True,
            )
            session.add(payment)
            await session.flush()
            payment_id = payment.id

        async def submit(total: int) -> bool | str:
            try:
                async with factory.begin() as session:
                    return await append_refund_observation(
                        session, quote_id=quote_id, payment_id=payment_id, cumulative_minor=total,
                        expected_previous_minor=0, actor="ci:test",
                    )
            except RefundJournalError:
                return "stale"

        outcomes = await asyncio.gather(submit(4000), submit(8000))
        assert outcomes.count(True) == 1 and outcomes.count("stale") == 1
        async with factory.begin() as session:
            rows = (await session.execute(select(refund_entries).where(
                refund_entries.c.payment_id == payment_id,
            ))).mappings().all()
            assert len(rows) == 1
            saved = rows[0]["cumulative_minor"]
            assert rows[0]["increment_minor"] == saved
            assert await append_refund_observation(
                session, quote_id=quote_id, payment_id=payment_id, cumulative_minor=12000,
                expected_previous_minor=saved, actor="ci:test",
            )
    finally:
        await engine.dispose()
