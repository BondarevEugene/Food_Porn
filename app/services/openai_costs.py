"""
==========================================================
FOOD_PORN

Module: OpenAI Organization Cost Synchronizer
Layer: Service

Responsibilities:
    - Import actual billed OpenAI cost buckets with an organization Admin key
    - Store idempotent provider ledger rows for CRM reconciliation
    - Run periodically without delaying application startup
==========================================================
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.crm import openai_project_cost
from app.crm.openai_balance import balance_report
from app.database.models import ProviderCost
from app.services.factory_alerts import FactoryAlertNotifier

logger = logging.getLogger(__name__)


def _utc_timestamp(value: Any) -> datetime:
    return datetime.fromtimestamp(int(value), tz=UTC)


def _external_key(bucket: dict[str, Any], item: dict[str, Any]) -> str:
    stable = {
        "start_time": bucket.get("start_time"),
        "end_time": bucket.get("end_time"),
        "currency": str((item.get("amount") or {}).get("currency") or "usd").lower(),
        "line_item": item.get("line_item"),
        "project_id": item.get("project_id"),
        "organization_id": item.get("organization_id"),
    }
    return hashlib.sha256(json.dumps(stable, sort_keys=True, default=str).encode()).hexdigest()


class OpenAICostSynchronizer:
    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        notifier: FactoryAlertNotifier | None = None,
    ) -> None:
        self.settings = settings
        self.notifier = notifier
        self._sync_lock = asyncio.Lock()
        self.session_factory = session_factory
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self.last_error: str | None = None
        self.last_synced_at: datetime | None = None

    @property
    def configured(self) -> bool:
        secret = getattr(self.settings, "openai_admin_api_key", None)
        key = secret.get_secret_value() if secret is not None else ""
        return bool(key and key != "replace_me")

    async def start(self) -> None:
        if not getattr(self.settings, "openai_cost_sync_enabled", False) or not self.configured or self._task:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="openai-cost-sync")

    async def stop(self) -> None:
        if not self._task:
            return
        self._stop.set()
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.sync_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("OpenAI cost synchronization failed")
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=getattr(self.settings, "openai_cost_sync_interval_minutes", 60) * 60,
                )
            except TimeoutError:
                pass

    async def sync_once(self, *, days: int | None = None) -> int:
        async with self._sync_lock:
            return await self._sync_locked(days=days)

    async def _sync_locked(self, *, days: int | None = None) -> int:
        if not self.configured:
            raise RuntimeError("OPENAI_ADMIN_API_KEY is not configured")
        end = datetime.now(UTC)
        begin = (end - timedelta(days=days or getattr(self.settings, "openai_cost_sync_days", 35))).replace(
            hour=0, minute=0, second=0, microsecond=0,
        )
        buckets = await self._fetch(begin, end)
        project_scope = openai_project_cost.scope(self.settings, end)
        dated_costs = openai_project_cost.snapshot(project_scope, begin, end, buckets) if project_scope else None
        imported = 0
        async with self.session_factory() as session:
            for bucket in buckets:
                for item in bucket.get("results") or []:
                    imported += await self._store(session, bucket, item)
            if dated_costs is not None:
                await openai_project_cost.store_snapshot(session, dated_costs)
            await session.commit()
        self.last_error = None
        self.last_synced_at = datetime.now(UTC)
        if self.notifier:
            try:
                async with self.session_factory() as session:
                    report = await balance_report(session, self)
                if not getattr(self.settings, "openai_project_id", "") and report["status"] in {"warning", "critical"}:
                    await self.notifier.notify(
                        "openai:balance:" + report["status"],
                        f"⚠️ OpenAI: расчётный остаток ${report['estimated_usd']:.2f}. "
                        "Проверьте фактический баланс в OpenAI → Billing.",
                    )
            except Exception:
                logger.exception("OpenAI financial alert failed")
        logger.info("OpenAI cost synchronization complete: %s new rows", imported)
        return imported

    async def _fetch(self, begin: datetime, end: datetime) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "start_time": int(begin.timestamp()),
            "end_time": int(end.timestamp()),
            "bucket_width": "1d",
            "limit": 180,
            "group_by": ["project_id", "line_item"],
        }
        project_id = getattr(self.settings, "openai_project_id", "")
        if project_id:
            params["project_ids"] = [project_id]
        output: list[dict[str, Any]] = []
        page: str | None = None
        seen_pages: set[str] = set()
        client = AsyncOpenAI(
            admin_api_key=self.settings.openai_admin_api_key.get_secret_value(),
            timeout=30,
            max_retries=2,
        )
        try:
            while True:
                if page:
                    params["page"] = page
                response = await client.admin.organization.usage.costs(**params)
                payload = response.model_dump()
                data = payload.get("data")
                if not isinstance(data, list) or type(payload.get("has_more")) is not bool:
                    raise RuntimeError("OpenAI costs response has no data list")
                if any(not isinstance(item, dict) for item in data):
                    raise RuntimeError("Invalid OpenAI Costs data")
                output.extend(data)
                if not payload.get("has_more"):
                    break
                page = payload.get("next_page")
                if not isinstance(page, str) or not page or page in seen_pages or len(seen_pages) >= 50:
                    raise RuntimeError("Invalid OpenAI Costs pagination")
                seen_pages.add(page)
        finally:
            await client.close()
        return output

    async def _store(
        self, session: AsyncSession, bucket: dict[str, Any], item: dict[str, Any]
    ) -> int:
        amount = item.get("amount") or {}
        value = Decimal(str(amount.get("value", "0")))
        key = _external_key(bucket, item)
        currency = str(amount.get("currency") or "usd").lower()
        existing = (await session.execute(select(ProviderCost).where(
            ProviderCost.provider == "openai",
            ProviderCost.bucket_start == _utc_timestamp(bucket["start_time"]),
            ProviderCost.project_id == item.get("project_id"),
            ProviderCost.line_item == item.get("line_item"),
            ProviderCost.currency == currency,
        ).order_by(ProviderCost.id).with_for_update())).scalars().all()
        matching = [row for row in existing if (row.details or {}).get("organization_id") == item.get("organization_id")]
        if matching:
            row = matching[0]
            for duplicate in matching[1:]:
                await session.delete(duplicate)
            row.amount = value
            row.bucket_end = _utc_timestamp(bucket["end_time"])
            await session.flush()
            return 0
        session.add(
            ProviderCost(
                provider="openai",
                external_key=key,
                bucket_start=_utc_timestamp(bucket["start_time"]),
                bucket_end=_utc_timestamp(bucket["end_time"]),
                amount=value,
                currency=str(amount.get("currency") or "usd").lower(),
                project_id=item.get("project_id"),
                line_item=item.get("line_item"),
                details={"organization_id": item.get("organization_id")},
            )
        )
        return 1
