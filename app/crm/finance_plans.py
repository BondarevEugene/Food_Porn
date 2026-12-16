"""Manual budgets and recurring payment plans, separate from actual expenses."""

import json
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.crm.models import Expense
from app.database.models import AppSetting

from .expense_policy import put_json

PLAN_KEY = "finance:plans"


async def plans(session):
    row = await session.get(AppSetting, PLAN_KEY)
    return json.loads(row.value) if row else []


async def save_plan(session, entry):
    rows = await plans(session)
    rows = [row for row in rows if row["id"] != entry["id"]]
    rows.append(entry)
    await put_json(session, PLAN_KEY, rows)


def planned_in_month(entry, year, month):
    if not entry["active"]:
        return False
    start = date.fromisoformat(entry["start"])
    offset = (year - start.year) * 12 + month - start.month
    if offset < 0:
        return False
    end = entry.get("end")
    if end and (year, month) > (date.fromisoformat(end).year, date.fromisoformat(end).month):
        return False
    repeat = entry["repeat"]
    return offset == 0 if repeat == "once" else offset % {"monthly": 1, "quarterly": 3, "yearly": 12}[repeat] == 0


async def budget_report(session, year):
    entries = await plans(session)
    actual = (await session.execute(
        select(Expense).where(
            Expense.voided.is_(False), Expense.occurred_on >= date(year, 1, 1),
            Expense.occurred_on <= date(year, 12, 31),
        )
    )).scalars().all()
    months = []
    for month in range(1, 13):
        scheduled = [entry for entry in entries if planned_in_month(entry, year, month)]
        currencies = {}
        for currency in ("UAH", "USD", "EUR"):
            target = sum((Decimal(entry["amount"]) for entry in scheduled if entry["currency"] == currency), Decimal(0))
            paid = sum((row.amount for row in actual if row.occurred_on.month == month and row.currency == currency), Decimal(0))
            currencies[currency] = {"planned": str(target), "actual": str(paid), "variance": str(target - paid)}
        months.append({"month": month, "currencies": currencies, "scheduled": scheduled})
    return {"year": year, "plans": entries, "months": months}
