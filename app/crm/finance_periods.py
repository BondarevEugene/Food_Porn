"""Administrative month snapshots and explicit break-even assumptions."""

import json
from decimal import ROUND_CEILING, Decimal

from app.crm.expense_policy import put_json
from app.database.models import AppSetting


def period_key(year, month):
    return f"finance:closed:{year:04d}-{month:02d}"


async def closed_period(session, year, month):
    row = await session.get(AppSetting, period_key(year, month))
    return json.loads(row.value) if row else None


async def save_period(session, year, month, snapshot):
    await put_json(session, period_key(year, month), snapshot)


def break_even(price, variable_cost, fixed_cost):
    contribution = price - variable_cost
    if contribution <= 0:
        return {"orders": None, "revenue": None, "contribution": str(contribution)}
    orders = (fixed_cost / contribution).to_integral_value(rounding=ROUND_CEILING)
    return {"orders": int(orders), "revenue": str(orders * price), "contribution": str(contribution)}


async def scenarios(session):
    row = await session.get(AppSetting, "finance:break_even")
    return json.loads(row.value) if row else {}


async def save_scenario(session, product, data):
    values = await scenarios(session)
    values[product] = data
    await put_json(session, "finance:break_even", values)


def scenario_report(values):
    return {key: {**value, **break_even(Decimal(value["price"]), Decimal(value["variable_cost"]),
                                        Decimal(value["fixed_cost"]))}
            for key, value in values.items()}
