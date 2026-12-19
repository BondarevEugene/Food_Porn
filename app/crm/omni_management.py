"""Read-only operational aggregates for the paired OmniFactory. No amounts or customer records."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.crm.omni_attention import HEADERS, counts, verify
from app.crm.service import order_queries
from app.database.models import Menu, MenuStatus
from app.database.session import async_session_maker

PATH = "/internal/omni/v1/management"
DOMAIN = "omni.food-porn.management.v1"
WINDOWS = (7, 30, 90)
PRODUCTS = ("menu", "gift")
BACKLOG = {
    "wait_payment": (MenuStatus.WAITING_FOR_PAYMENT,),
    "production": (MenuStatus.QUEUED, MenuStatus.IMAGES_READY, MenuStatus.PARTIAL_SUCCESS, MenuStatus.PAID),
    "print": (MenuStatus.SENT_TO_PRINTSHOP,),
    "failed": (MenuStatus.FAILED,),
}
FIELDS = (
    "created", "draft", "commercial", "converted", "vip", "unclassified",
    "paid_cash", "paid_stars",
)
router = APIRouter(include_in_schema=False)


async def operations(session, *, now: datetime, days: int) -> dict:
    window = timedelta(days=days)
    orders = order_queries(actual_payment_dates=True).c
    rows = []
    for start, end in ((now - window, now), (now - window * 2, now - window)):
        created = (orders.created_at >= start) & (orders.created_at < end)
        qualified = orders.qualified.is_(True)
        included = orders.payment_kind.in_(("unpaid", "cash", "stars"))
        paid_at = (orders.paid_at >= start) & (orders.paid_at < end)
        grouped = (await session.execute(
            select(
                orders.product,
                func.count().filter(created).label("created"),
                func.count().filter(created, ~qualified).label("draft"),
                func.count().filter(created, qualified, included).label("commercial"),
                func.count().filter(
                    created, qualified, orders.payment_kind.in_(("cash", "stars")),
                    paid_at, orders.paid_at >= orders.created_at,
                ).label("converted"),
                func.count().filter(created, orders.payment_kind == "vip").label("vip"),
                func.count().filter(created, orders.payment_kind == "unclassified").label("unclassified"),
                func.count().filter(paid_at, orders.payment_kind == "cash").label("paid_cash"),
                func.count().filter(paid_at, orders.payment_kind == "stars").label("paid_stars"),
            ).where(created | paid_at).group_by(orders.product)
        )).mappings()
        keyed = {row["product"]: {key: int(row[key]) for key in FIELDS} for row in grouped}
        rows.append({product: keyed.get(product, dict.fromkeys(FIELDS, 0)) for product in PRODUCTS})
    by_status = dict((await session.execute(
        select(Menu.status, func.count()).where(Menu.created_at < now).group_by(Menu.status)
    )).all())
    return {
        "current": rows[0], "previous": rows[1],
        "backlog": {key: sum(by_status.get(status, 0) for status in statuses) for key, statuses in BACKLOG.items()},
        "incidents": await counts(session, now=now),
    }


@router.get(PATH + "/{days}")
async def management(request: Request, response: Response, days: int):
    if days not in WINDOWS:
        raise HTTPException(404, "Unknown period", headers=HEADERS)
    verify(request, path=f"{PATH}/{days}", domain=DOMAIN)
    now = datetime.now(UTC)
    try:
        async with async_session_maker() as session:
            summary = await operations(session, now=now, days=days)
    except SQLAlchemyError:
        raise HTTPException(503, "Management data unavailable", headers=HEADERS) from None
    response.headers.update(HEADERS)
    return {"version": 1, "bot_key": "food_porn", "days": days, "generated_at": now.isoformat(), **summary}
