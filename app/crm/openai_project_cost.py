"""An attribution-safe OpenAI Costs snapshot for this bot, not the organisation balance."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from app.database.models import AppSetting

SNAPSHOT_KEY = "openai_bot_cost_snapshot_v1"
PROJECT_RE = re.compile(r"proj_[A-Za-z0-9_-]{1,96}")


@dataclass(frozen=True)
class CostView:
    state: str
    amount_usd: str | None = None
    from_utc: str | None = None
    through_utc: str | None = None

    def export(self) -> dict:
        return asdict(self)


def scope(settings, now: datetime):
    """An explicit start date confirms the configured project is dedicated since then."""
    project_id = getattr(settings, "openai_project_id", "").strip()
    raw = getattr(settings, "openai_bot_cost_since", "").strip()
    try:
        since = date.fromisoformat(raw)
    except ValueError:
        return None
    if since > now.date() or not PROJECT_RE.fullmatch(project_id) or raw != since.isoformat():
        return None
    return project_id, since.isoformat()


def snapshot(project_scope, begin: datetime, end: datetime, buckets: list[dict]) -> dict:
    """Record a complete response for a strictly project-filtered UTC request."""
    project, _ = project_scope
    daily: dict[str, Decimal] = {}
    for bucket in buckets:
        start = datetime.fromtimestamp(int(bucket["start_time"]), UTC)
        if (not begin <= start < end or start.time() != datetime.min.time()
                or not isinstance(bucket.get("results"), list)):
            raise ValueError("Invalid OpenAI Costs bucket")
        key = start.date().isoformat()
        if key in daily:
            raise ValueError("Duplicate OpenAI Costs bucket")
        daily[key] = Decimal(0)
        for item in bucket["results"]:
            if not isinstance(item, dict) or item.get("project_id") != project:
                raise ValueError("Unexpected OpenAI Costs project")
            amount = item.get("amount")
            if (not isinstance(amount, dict) or str(amount.get("currency", "")).lower() != "usd"
                    or amount.get("value") is None):
                raise ValueError("Invalid OpenAI Costs amount")
            value = Decimal(str(amount["value"]))
            if not value.is_finite() or abs(value) >= Decimal("1e12"):
                raise ValueError("Invalid OpenAI Costs amount")
            daily[key] += value
    return {
        "scope": list(project_scope), "from": begin.isoformat(), "through": end.isoformat(),
        "days": {key: str(value) for key, value in daily.items()},
    }


async def store_snapshot(session, payload: dict) -> None:
    data = json.dumps(payload, separators=(",", ":"))
    row = await session.get(AppSetting, SNAPSHOT_KEY)
    if row is None:
        session.add(AppSetting(key=SNAPSHOT_KEY, value=data, description="Last verified dedicated-project Costs import"))
    else:
        row.value = data


async def project_view(session, settings, start: datetime, end: datetime, *, now: datetime | None = None) -> CostView:
    now = now or datetime.now(UTC)
    binding = scope(settings, now)
    if binding is None:
        return CostView("unconfigured")
    row = await session.get(AppSetting, SNAPSHOT_KEY)
    if row is None or len(row.value) > 32_000:
        return CostView("unavailable")
    try:
        result = json.loads(row.value)
        if result["scope"] != list(binding):
            return CostView("unavailable")
        low = datetime.fromisoformat(result["from"])
        high = datetime.fromisoformat(result["through"])
        dedicated = datetime.fromisoformat(binding[1]).replace(tzinfo=UTC)
        if not low <= high <= now + timedelta(minutes=5) or low.time() != datetime.min.time():
            return CostView("unavailable")
        first = max(start, low, dedicated)
        last = min(end, high)
        if first >= last or first.time() != datetime.min.time():
            return CostView("unavailable")
        total = sum((
            Decimal(value) for key, value in result["days"].items()
            if first <= datetime.fromisoformat(key).replace(tzinfo=UTC) < last
        ), Decimal(0))
        if not total.is_finite():
            return CostView("unavailable")
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation, OverflowError):
        return CostView("unavailable")
    # Preserve sub-cent provider costs; round once at the display boundary.
    amount = format(total.quantize(Decimal("0.00000001")), "f").rstrip("0")
    integral, _, fraction = amount.partition(".")
    return CostView(
        "complete" if first == start and last == end else "partial",
        f"{integral}.{fraction.ljust(2, '0')}", first.isoformat(), last.isoformat(),
    )
