"""Verified provider-project amounts do not include shared or unattributed expenses."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr
from test_roadmap_v1 import database  # noqa: F401

from app.config import Settings
from app.crm import openai_project_cost, service
from app.crm.omni_finance import calendar_tables
from app.database.models import AIGenerationLog, ProviderCost
from app.services.openai_costs import OpenAICostSynchronizer

PROJECT = "proj_food_test"


def config(start):
    return Settings(
        _env_file=None, openai_project_id=PROJECT, openai_bot_cost_since=start.date().isoformat(),
        openai_admin_api_key=SecretStr("test-only"), usd_exchange_rate=Decimal("40"),
    )


def bucket(start, project=PROJECT, amount="2.50"):
    return {
        "start_time": int(start.timestamp()), "end_time": int((start + timedelta(days=1)).timestamp()),
        "results": [{"project_id": project, "line_item": "images", "amount": {"value": amount, "currency": "usd"}}],
    }


@pytest.mark.asyncio
async def test_sync_filters_costs_and_saves_verified_window(database, monkeypatch):  # noqa: F811
    now = datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day = today - timedelta(days=3)
    settings = config(day)
    sync = OpenAICostSynchronizer(settings, database)
    fetch = AsyncMock(return_value=[bucket(day)])
    monkeypatch.setattr(sync, "_fetch", fetch)
    await sync.sync_once(days=7)

    async with database() as session:
        # Unrelated project and organisation totals in the legacy ledger never leak into the bot view.
        for key, project in (("other", "proj_other"), ("shared", None)):
            session.add(ProviderCost(
                provider="openai", external_key=key, bucket_start=day, bucket_end=day + timedelta(days=1),
                amount=Decimal("100"), currency="usd", project_id=project,
            ))
        await session.commit()
        view = await openai_project_cost.project_view(session, settings, day, today)
        assert view.state == "complete" and view.amount_usd == "2.50"
        partial = await openai_project_cost.project_view(session, settings, day - timedelta(days=1), today)
        assert partial.state == "partial" and partial.amount_usd == "2.50"
        zero = await openai_project_cost.project_view(session, settings, day + timedelta(days=1), today)
        assert zero.state == "complete" and zero.amount_usd == "0.00"
        # Revoking or changing attribution cannot reuse the previous binding.
        changed = settings.model_copy(update={"openai_project_id": "proj_different"})
        assert (await openai_project_cost.project_view(session, changed, day, today)).amount_usd is None

    fetch.return_value = [bucket(day, project=None)]
    with pytest.raises(ValueError, match="Unexpected OpenAI Costs project"):
        await sync.sync_once(days=7)
    async with database() as session:
        assert (await openai_project_cost.project_view(session, settings, day, today)).amount_usd == "2.50"

    # A verified correction to zero replaces the snapshot, so removed entries do not survive there.
    fetch.return_value = []
    await sync.sync_once(days=7)
    async with database() as session:
        assert (await openai_project_cost.project_view(session, settings, day, today)).amount_usd == "0.00"


@pytest.mark.asyncio
async def test_finance_exports_project_charges_without_adding_local_estimate(database, monkeypatch):  # noqa: F811
    start = datetime(2026, 4, 1, tzinfo=UTC)
    end = datetime(2026, 5, 1, tzinfo=UTC)
    settings = config(start)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    binding = openai_project_cost.scope(settings, end)
    payload = openai_project_cost.snapshot(binding, start, end, [bucket(start)])
    async with database() as session:
        session.add(AIGenerationLog(
            user_id=1, model_name="image-test", cost_usd=Decimal("4"),
            exchange_rate=Decimal("40"), cost_uah=Decimal("160"), created_at=start+timedelta(hours=2),
        ))
        await openai_project_cost.store_snapshot(session, payload)
        await session.commit()
        report = await service.calendar_finance(session, "month", 2026, 4)
        assert report["ai_cost_source"] == "openai_actual" and report["ai_cost_uah"] == "100.00"
        assert report["expenses_total_uah"] == "100.00"
        assert ["Списания проекта OpenAI", "2.50", "USD"] in calendar_tables(report)[2]["rows"]
        partial = await service.calendar_finance(session, "quarter", 2026, 2)
        assert partial["openai_project_cost"]["state"] == "partial"
        assert partial["ai_cost_source"] == "local_estimate" and partial["ai_cost_uah"] == "160.00"
