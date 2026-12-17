"""Management estimate and append-only record of previously paid taxes."""
from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import case, extract, func, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.crm.models import TaxMonth, TaxPayment
from app.crm.service import money, order_queries
from app.little_legend.order_quotes import order_quotes
from app.little_legend.payment_entitlement import receipts

ZERO = Decimal(0)
CENTS = Decimal(100)
PRODUCTS = ("menu", "gift", "little_legend")


def today_local() -> date:
    return datetime.now(ZoneInfo("Europe/Kyiv")).date()


def first_of_month(today: date) -> date:
    return today.replace(day=1)


def payable(receipts_uah: Decimal, rate_bps: int | None) -> Decimal | None:
    if rate_bps is None:
        return None
    return (receipts_uah * Decimal(rate_bps) / Decimal(10000)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP,
    )


async def monthly_receipts(session, year: int):
    """Use the Mini CRM cash/Stars evidence plus its verified book receipts."""
    begin, end = datetime(year, 1, 1, tzinfo=UTC), datetime(year + 1, 1, 1, tzinfo=UTC)
    entries = order_queries(actual_payment_dates=True).c
    order_month = extract("month", entries.paid_at)
    orders = await session.execute(
        select(order_month, entries.product, entries.payment_kind, func.sum(entries.amount), func.sum(entries.stars))
        .where(entries.paid_at >= begin, entries.paid_at < end, entries.payment_kind.in_(("cash", "stars")))
        .group_by(order_month, entries.product, entries.payment_kind),
    )
    undated_count, undated_money = (await session.execute(
        select(func.count(), func.sum(entries.amount))
        .where(entries.payment_kind == "cash", entries.paid_at.is_(None)),
    )).one()
    book_month = extract("month", receipts.c.verified_at)
    books = await session.execute(
        select(book_month, func.sum(receipts.c.amount_minor))
        .select_from(receipts.join(order_quotes, receipts.c.quote_id == order_quotes.c.id))
        .where(receipts.c.verified_at >= begin, receipts.c.verified_at < end,
               receipts.c.provider == "wayforpay", receipts.c.currency == "UAH",
               receipts.c.owner_id == order_quotes.c.owner_id,
               receipts.c.amount_minor == order_quotes.c.price_minor,
               order_quotes.c.currency == "UAH", order_quotes.c.edition == "digital")
        .group_by(book_month),
    )
    cash = {i: dict.fromkeys(PRODUCTS, ZERO) for i in range(1, 13)}
    stars = dict.fromkeys(range(1, 13), 0)
    for month, product, kind, amount, star_amount in orders:
        if kind == "cash" and product in PRODUCTS:
            cash[int(month)][product] += Decimal(amount or 0)
        if kind == "stars":
            stars[int(month)] += int(star_amount or 0)
    for month, minor in books:
        cash[int(month)]["little_legend"] += Decimal(minor or 0) / CENTS
    return cash, stars, int(undated_count), money(undated_money)


async def year_report(session, year: int, *, include_payments: bool = True):
    today = today_local()
    lower, upper = date(year, 1, 1), date(year + 1, 1, 1)
    cash, stars, undated_count, undated_uah = await monthly_receipts(session, year)
    rates = dict((await session.execute(
        select(TaxMonth.month, TaxMonth.rate_bps).where(TaxMonth.month >= lower, TaxMonth.month < upper),
    )).all())
    entries = []
    if include_payments:
        entries = (await session.scalars(
            select(TaxPayment).where(TaxPayment.month >= lower, TaxPayment.month < upper)
            .order_by(TaxPayment.paid_on.desc(), TaxPayment.created_at.desc(), TaxPayment.id),
        )).all()
        paid_by_month = {}
        for row in entries:
            paid_by_month[row.month] = paid_by_month.get(row.month, 0) + (
                -row.amount_minor if row.reverses_id else row.amount_minor
            )
    else:
        signed_minor = case(
            (TaxPayment.reverses_id.is_not(None), -TaxPayment.amount_minor),
            else_=TaxPayment.amount_minor,
        )
        paid_by_month = dict((await session.execute(
            select(TaxPayment.month, func.sum(signed_minor))
            .where(TaxPayment.month >= lower, TaxPayment.month < upper)
            .group_by(TaxPayment.month),
        )).all())
    reversed_ids = {row.reverses_id for row in entries if row.reverses_id}
    months = []
    for i in range(1, 13):
        month = date(year, i, 1)
        received = sum(cash[i].values(), ZERO)
        paid = Decimal(paid_by_month.get(month, 0)) / CENTS
        rate = rates.get(month)
        estimate = payable(received, rate)
        months.append({
            "month": i, "cash_uah": money(received),
            "products_uah": {product: money(amount) for product, amount in cash[i].items()},
            "stars_excluded": stars[i],
            "rate_pct": None if rate is None else money(Decimal(rate) / CENTS),
            "estimated_uah": None if estimate is None else money(estimate),
            "paid_uah": money(paid),
            "remaining_uah": None if estimate is None else money(max(ZERO, estimate - paid)),
            "overpaid_uah": None if estimate is None else money(max(ZERO, paid - estimate)),
            "can_edit_rate": month <= first_of_month(today),
            "can_record_payment": month < first_of_month(today),
        })
    return {
        "year": year, "today": today.isoformat(), "months": months,
        "undated": {"cash_count": undated_count, "cash_uah": undated_uah},
        "total_paid_uah": money(Decimal(sum(paid_by_month.values())) / CENTS),
        "payments": [{
            "id": row.id, "month": row.month.month, "paid_on": row.paid_on.isoformat(),
            "amount_uah": money(Decimal(row.amount_minor) / CENTS), "note": row.note,
            "recorded_at": row.created_at.isoformat(),
            "reversal": bool(row.reverses_id), "reversed": row.id in reversed_ids,
        } for row in entries],
    }


async def save_rate(session, month: date, rate_pct: Decimal | None, actor: str) -> None:
    fields = {"rate_bps": None if rate_pct is None else int(rate_pct * CENTS),
              "updated_at": datetime.now(UTC), "updated_by": actor}
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else postgres_insert
    await session.execute(insert(TaxMonth).values(month=month, **fields).on_conflict_do_update(
        index_elements=[TaxMonth.month], set_=fields,
    ))
