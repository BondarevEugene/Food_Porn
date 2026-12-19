"""Reconciled OpenAI spend and explicitly estimated prepaid balance."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.database.models import AppSetting, ProviderCost

KEY = "openai_balance_guardian"


def estimate_balance(anchor, spent, warning, critical):
    if anchor is None:
        return None, "unconfigured"
    remaining = Decimal(str(anchor)) - Decimal(str(spent))
    status = "critical" if remaining <= critical else "warning" if remaining <= warning else "normal"
    return remaining, status


def forecast_days(remaining, average, threshold=0):
    if remaining is None or average <= 0:
        return None
    return max(Decimal(0), (Decimal(str(remaining)) - Decimal(str(threshold))) / Decimal(str(average)))


async def balance_report(session, synchronizer=None):
    row = await session.get(AppSetting, KEY)
    config = json.loads(row.value) if row else {}
    now = datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    anchor_day = datetime.fromisoformat(config["date"]).replace(tzinfo=UTC) if row else None
    start = min(today - timedelta(days=29), anchor_day) if anchor_day else today - timedelta(days=29)
    project = getattr(getattr(synchronizer, "settings", None), "openai_project_id", "").strip()
    query = select(ProviderCost.bucket_start, ProviderCost.amount, ProviderCost.line_item, ProviderCost.project_id).where(
        ProviderCost.provider == "openai", ProviderCost.currency == "usd",
        ProviderCost.bucket_start >= start, ProviderCost.bucket_start <= now,
    )
    if project:
        query = query.where(ProviderCost.project_id == project)
    result = await session.execute(query)
    daily = {}
    categories = {}
    projects = {}
    since_anchor = Decimal(0)
    for bucket, amount, item, project in result:
        day = bucket.date().isoformat()
        daily[day] = daily.get(day, Decimal(0)) + amount
        if day >= (today - timedelta(days=29)).date().isoformat():
            categories[item or "Unspecified"] = categories.get(item or "Unspecified", Decimal(0)) + amount
            projects[project or "Unassigned"] = projects.get(project or "Unassigned", Decimal(0)) + amount
        if anchor_day and day >= anchor_day.date().isoformat():
            since_anchor += amount
    series = [{"date": (today - timedelta(days=i)).date().isoformat(),
               "usd": float(daily.get((today - timedelta(days=i)).date().isoformat(), 0))}
              for i in range(29, -1, -1)]
    warning = Decimal(str(config.get("warning", 10)))
    critical = Decimal(str(config.get("critical", 5)))
    remaining, status = estimate_balance(None if project else config.get("balance"), since_anchor, warning, critical)
    synced = getattr(synchronizer, "last_synced_at", None)
    average = sum((Decimal(str(x["usd"])) for x in series[-8:-1]), Decimal(0)) / 7
    return {
        "average_completed_7d_usd": average,
        "days_to_zero": forecast_days(remaining, average) if synced else None,
        "days_to_critical": forecast_days(remaining, average, critical) if synced else None,
        "forecast_basis": "7 completed UTC days; missing imported charges may distort estimate",
        "config": config, "estimated_usd": remaining, "status": status,
        "spent_since_anchor": since_anchor, "today_usd": series[-1]["usd"],
        "seven_day_usd": sum(x["usd"] for x in series[-7:]),
        "thirty_day_usd": sum(x["usd"] for x in series),
        "daily": series, "line_items": categories, "projects": projects,
        "last_sync": synced, "configured": bool(getattr(synchronizer, "configured", False)),
        "warning": warning, "critical": critical,
        "scope": "project" if project else "organization", "estimate_only": True,
    }
