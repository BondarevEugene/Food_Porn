"""Calendar management accounts; direct AI estimates are not added to provider charges."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.crm.expense_policy import allocate, metadata
from app.crm.finance_periods import closed_period
from app.crm.models import Expense
from app.crm.service import calendar_bounds, calendar_finance, money, order_queries
from app.database.models import AIGenerationLog, ProviderCost
from app.little_legend.order_quotes import order_quotes
from app.little_legend.payment_entitlement import receipts

ZERO = Decimal(0)


def percent(numerator, denominator):
    return money(Decimal(numerator) * 100 / Decimal(denominator)) if denominator > 0 else None


async def monthly_profitability(session, year: int):
    orders = order_queries()
    now = datetime.now(UTC)
    months = []
    totals = {"revenue": ZERO, "cost": ZERO, "profit": ZERO}
    for month in range(1, 13):
        begin, end = calendar_bounds("month", year, month)
        if begin > now:
            break
        snapshot = await closed_period(session, year, month)
        if snapshot:
            record = dict(snapshot["report"])
            for name, field in (("revenue", "revenue_uah"), ("cost", "expenses_total_uah"),
                                ("profit", "balance_uah")):
                totals[name] += Decimal(record[field])
            record.update({
                "closed": True, "closed_at": snapshot["closed_at"],
                "cumulative_revenue_uah": money(totals["revenue"]),
                "cumulative_cost_uah": money(totals["cost"]),
                "cumulative_profit_uah": money(totals["profit"]),
                "cumulative_margin_pct": percent(totals["profit"], totals["revenue"]),
            })
            months.append(record)
            continue
        account = await calendar_finance(session, "month", year, month)
        direct = (await session.execute(
            select(AIGenerationLog.product_type, func.sum(AIGenerationLog.cost_uah),
                   func.count(func.distinct(AIGenerationLog.order_id)))
            .where(AIGenerationLog.created_at >= begin, AIGenerationLog.created_at < end)
            .group_by(AIGenerationLog.product_type)
        )).all()
        paid = (await session.execute(
            select(orders.c.product, func.count(), func.sum(orders.c.amount))
            .where(orders.c.payment_kind == "cash", orders.c.paid_at >= begin, orders.c.paid_at < end)
            .group_by(orders.c.product)
        )).all()
        by_cost = {key or "unallocated": (Decimal(cost or 0), count) for key, cost, count in direct}
        by_paid = {key: (count, Decimal(amount or 0)) for key, count, amount in paid}
        verified = (await session.execute(
            select(func.count(), func.sum(receipts.c.amount_minor))
            .select_from(receipts.join(order_quotes, receipts.c.quote_id == order_quotes.c.id))
            .where(
                receipts.c.verified_at >= begin, receipts.c.verified_at < end,
                receipts.c.provider == "wayforpay", receipts.c.currency == "UAH",
                receipts.c.owner_id == order_quotes.c.owner_id,
                receipts.c.amount_minor == order_quotes.c.price_minor,
                order_quotes.c.currency == "UAH", order_quotes.c.edition == "digital",
            )
        )).one()
        legend_revenue = Decimal(verified[1] or 0) / 100
        by_paid["little_legend"] = (int(verified[0]), legend_revenue)
        account["revenue_by_product"]["little_legend"] = money(legend_revenue)
        account["revenue_uah"] = money(Decimal(account["revenue_uah"]) + legend_revenue)
        account["balance_uah"] = money(Decimal(account["revenue_uah"]) - Decimal(account["expenses_total_uah"]))
        allocated = {}
        category_totals = {}
        manual_rows = (await session.execute(
            select(Expense).where(Expense.voided.is_(False), Expense.currency == "UAH",
                                  Expense.occurred_on >= begin.date(), Expense.occurred_on < end.date())
        )).scalars().all()
        for expense in manual_rows:
            meta = await metadata(session, expense.id)
            category_totals[expense.category] = category_totals.get(expense.category, ZERO) + expense.amount
            shares = allocate(expense.amount, meta.get("product", "all"), meta.get("allocation", "none"),
                              {key: value[1] for key, value in by_paid.items()},
                              {key: value[0] for key, value in by_paid.items()}, meta.get("weights"))
            for key, amount in shares.items():
                allocated[key] = allocated.get(key, ZERO) + amount
        products = []
        for key in sorted(set(by_cost) | set(by_paid) | set(allocated) | {"menu", "gift"}):
            cost, generated = by_cost.get(key, (ZERO, 0))
            count, revenue = by_paid.get(key, (0, ZERO))
            overhead = allocated.get(key, ZERO)
            full_cost = cost + overhead
            products.append({
                "product": key, "paid_orders": count, "tracked_orders": generated,
                "revenue_uah": money(revenue) if key in ("menu", "gift", "little_legend") else None,
                "direct_ai_uah": money(cost),
                "allocated_expenses_uah": money(overhead),
                "full_tracked_cost_uah": money(full_cost),
                "full_cost_per_tracked_order_uah": money(full_cost / generated) if generated else None,
                "result_after_allocated_expenses_uah": money(revenue - full_cost) if key in ("menu", "gift", "little_legend") else None,
                "margin_after_allocated_expenses_pct": percent(revenue - full_cost, revenue) if key in ("menu", "gift", "little_legend") else None,
                "ai_per_tracked_order_uah": money(cost / generated) if generated else None,
                "contribution_uah": money(revenue - cost) if key in ("menu", "gift", "little_legend") else None,
                "contribution_margin_pct": percent(revenue - cost, revenue) if key in ("menu", "gift", "little_legend") else None,
            })
        revenue = Decimal(account["revenue_uah"])
        cost = Decimal(account["expenses_total_uah"])
        profit = revenue - cost
        totals["revenue"] += revenue
        totals["cost"] += cost
        totals["profit"] += profit
        months.append({
            **account, "month": month, "products": products, "closed": False,
            "manual_expenses_by_category": {key: money(value) for key, value in category_totals.items()},
            "unallocated_expenses_uah": money(allocated.get("unallocated", ZERO)),
            "margin_pct": percent(profit, revenue),
            "return_on_cost_pct": percent(profit, cost),
            "cumulative_revenue_uah": money(totals["revenue"]),
            "cumulative_cost_uah": money(totals["cost"]),
            "cumulative_profit_uah": money(totals["profit"]),
            "cumulative_margin_pct": percent(totals["profit"], totals["revenue"]),
            "local_direct_ai_uah": money(sum((value[0] for value in by_cost.values()), ZERO)),
        })
    return {
        "year": year, "months": months,
        "totals": {key: money(value) for key, value in totals.items()},
        "margin_pct": percent(totals["profit"], totals["revenue"]),
        "return_on_cost_pct": percent(totals["profit"], totals["cost"]),
        "coverage": "menu and gift cash revenue plus verified Little Legend UAH receipts; closed snapshots retain original coverage",
        "basis": "payment date and expense date UTC; direct AI by generation date",
    }


async def lifetime_profitability(session):
    """Use earliest recorded activity rather than an arbitrary reporting year."""
    orders = order_queries()
    earliest = [
        await session.scalar(select(func.min(column)))
        for column in (
            orders.c.paid_at, Expense.occurred_on, AIGenerationLog.created_at,
            ProviderCost.bucket_start, receipts.c.verified_at,
        )
    ]
    current = datetime.now(UTC).year
    first = min((value.year for value in earliest if value is not None), default=current)
    totals = {"revenue": ZERO, "cost": ZERO, "profit": ZERO}
    years = []
    for year in range(max(2000, first), current + 1):
        report = await monthly_profitability(session, year)
        for key in totals:
            totals[key] += Decimal(report["totals"][key])
        years.append({"year": year, **report["totals"],
                      "cumulative_profit": money(totals["profit"]),
                      "margin_pct": report["margin_pct"]})
    return {"first_year": max(2000, first), "last_year": current, "years": years,
            "totals": {key: money(value) for key, value in totals.items()},
            "margin_pct": percent(totals["profit"], totals["revenue"]),
            "return_on_cost_pct": percent(totals["profit"], totals["cost"])}
