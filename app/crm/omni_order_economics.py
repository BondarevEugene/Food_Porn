"""Read-only order cohort evidence. No customer data, prompts or payment references leave this service."""
from __future__ import annotations

import hashlib
import hmac
import os
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import String, and_, case, cast, func, literal, select
from sqlalchemy.exc import SQLAlchemyError

from app.crm.models import GiftFulfillment, GiftPaymentReceipt, GiftPurchase
from app.crm.omni_finance import HEADERS, verify
from app.crm.omni_marketing import bounds, live_attempt, unique_star_charge
from app.database.models import AIGenerationLog, Customer, Menu, WallpaperOrder, WayForPayPayment
from app.database.session import async_session_maker
from app.little_legend.ai_cost_ledger import cost_receipts
from app.little_legend.order_quotes import order_quotes
from app.little_legend.payment_entitlement import receipts
from app.little_legend.writer_queue import WriterJob
from app.little_legend.writer_queue_store import writer_jobs

PATH = "/internal/omni/v1/order-economics"
MAX_ORDERS = 500
MAX_OPERATIONS = 20000
router = APIRouter(include_in_schema=False)
ZERO = Decimal(0)


def opaque_ref(key: str, product: str, order_id: str) -> str:
    return hmac.new(key.encode(), f"order-economics:{product}:{order_id}".encode(), hashlib.sha256).hexdigest()[:24]


def state(value):
    value = str(value or "").lower()
    if value in {"completed", "delivered", "ready", "sent_to_printshop"}:
        return "completed"
    if value in {"failed", "cancelled", "refunded"}:
        return value
    if value in {"queued", "processing", "paid", "running", "images_ready", "partial_success"}:
        return "in_progress"
    return "other"


def valid_cost(value):
    return value is not None and value.is_finite() and value >= 0


def row(product, identifier, owner, created, status, *, gross=None, stars=None, free=False):
    return {
        "product": product, "id": str(identifier), "owner": owner, "created_at": created,
        "state": state(status), "payment": "uah" if gross is not None else "stars" if stars is not None else
        "free" if free else "unverified", "gross_uah": gross, "stars": stars,
        "estimated_usd": None, "estimated_uah": None, "confirmed_usd": None,
        "operations": 0, "duplicate_logs": 0, "unidentified_logs": 0,
        "writer_retries": None, "unreconciled_jobs": None,
    }


def apply_costs(orders, logs):
    # The very same request echoed more than once is not evidence of a retry.
    # Conflicting duplicates are excluded completely, not averaged or counted twice.
    counts = Counter((x.provider, x.request_id) for x in logs if x.request_id)
    matched = defaultdict(list)
    for log in logs:
        namespace = {"menu": "menu", "wallpaper": "gift" if "-" in (log.order_id or "") else "legacy_gift"}.get(log.product_type)
        if log.operation == "wallpaper_ai_voice":
            continue  # optional video narration may belong to a separate sale
        order = orders.get((namespace, log.order_id))
        if order is None or log.user_id != order["owner"]:
            continue
        if log.request_id and counts[(log.provider, log.request_id)] != 1:
            order["duplicate_logs"] += 1
            continue
        if not log.request_id:
            order["unidentified_logs"] += 1
        if log.status == "success" and valid_cost(log.cost_usd) and valid_cost(log.cost_uah):
            matched[(namespace, log.order_id)].append(log)
    for identity, rows in matched.items():
        target = orders[identity]
        target["operations"] = len(rows)
        target["estimated_usd"] = sum((x.cost_usd for x in rows), ZERO)
        target["estimated_uah"] = sum((x.cost_uah for x in rows), ZERO)


async def cohort_orders(session, begin, end, now):
    pay = WayForPayPayment
    # Cohort by order creation; revenue includes evidence recorded up to the snapshot.
    # Do not label this a calendar cash-flow report.
    eligible = live_attempt(pay) & (pay.status == "approved") & (pay.transaction_status == "Approved") & (pay.paid_at < now)
    order_map = {}
    for model, kind, amount, paid, owner, status in (
        (Menu, "menu", Menu.price_amount, Menu.is_paid, Customer.telegram_user_id, Menu.status),
        (WallpaperOrder, "legacy_gift", WallpaperOrder.amount, WallpaperOrder.paid,
         WallpaperOrder.telegram_user_id, None),
    ):
        star_valid = (
            paid.is_(True) & (model.payment_system == "telegram_stars")
            & (model.stars_amount > 0) & (model.paid_at < now) & (model.payment_id != "")
        )
        # Unique charge across products, rather than merely a paid flag.
        query = select(
            model.id, owner.label("owner"), model.created_at,
            (cast(status, String) if status is not None else literal("other")).label("state"),
            pay.amount.label("gross"), pay.paid_at.label("cash_paid_at"),
            pay.delivery_sent_at.label("cash_sent_at"), model.paid_at.label("order_paid_at"),
            case((and_(star_valid, *unique_star_charge(model, kind="menu" if kind == "menu" else "wallpaper")),
                  model.stars_amount)).label("stars"),
            (paid.is_(True) & model.payment_system.in_(("vip_bypass", "vip", "free"))).label("free"),
        ).select_from(model)
        if kind == "menu":
            query = query.join(Customer, Customer.id == model.customer_id)
        else:
            query = query.where(~select(GiftFulfillment.purchase_id).where(GiftFulfillment.wallpaper_order_id == model.id).exists())
        query = query.outerjoin(pay, and_(
            pay.order_reference == model.payment_id, model.payment_system == "wayforpay",
            paid.is_(True), pay.product == ("menu" if kind == "menu" else "wallpaper"),
            pay.reference_id == cast(model.id, String), pay.telegram_user_id == owner,
            pay.amount == amount, eligible,
        )).where(model.created_at >= begin, model.created_at < end).limit(MAX_ORDERS + 1)
        for item in (await session.execute(query)).all():
            target = row(kind, item.id, item.owner, item.created_at, item.state,
                         gross=item.gross, stars=item.stars, free=item.free)
            target["paid_at"] = item.cash_paid_at if item.gross is not None else item.order_paid_at if item.stars is not None else None
            target["provider_sent_at"] = item.cash_sent_at if item.gross is not None else None
            order_map[(kind, str(item.id))] = target
    g, r, f = GiftPurchase, GiftPaymentReceipt, GiftFulfillment
    gift_query = (
        select(g.id, g.telegram_user_id, g.created_at, f.status, pay.amount, g.product_choice, pay.paid_at)
        .select_from(g).outerjoin(f, f.purchase_id == g.id)
        .outerjoin(r, and_(r.purchase_id == g.id, r.provider == "wayforpay", r.amount == g.total_amount,
                           r.currency == g.currency, r.verified_at < now, g.status == "paid"))
        .outerjoin(pay, and_(pay.order_reference == r.provider_payment_id, pay.product == "gift_purchase",
                            pay.reference_id == g.id, pay.telegram_user_id == g.telegram_user_id,
                            pay.amount == r.amount, pay.currency == r.currency, eligible))
        .where(g.created_at >= begin, g.created_at < end).limit(MAX_ORDERS + 1)
    )
    for identifier, owner, created, status, gross, choice, paid_at in (await session.execute(gift_query)).all():
        kind = {"collage": "gift", "video": "gift_video", "both": "gift_bundle"}.get(choice, "gift_other")
        target = row(kind, identifier, owner, created, status, gross=gross)
        target["paid_at"] = paid_at if gross is not None else None
        order_map[("gift", identifier)] = target
    q, r = order_quotes, receipts
    ll_query = (
        select(q.c.id, q.c.story_id, q.c.owner_id, q.c.created_at, pay.amount, pay.paid_at)
        .select_from(q).outerjoin(r, and_(
            r.c.quote_id == q.c.id, r.c.owner_id == q.c.owner_id, r.c.provider == "wayforpay",
            r.c.amount_minor == q.c.price_minor, r.c.currency == "UAH", r.c.verified_at < now,
        )).outerjoin(pay, and_(
            pay.order_reference == r.c.provider_reference, pay.product == "little_legend",
            pay.reference_id == cast(q.c.id, String), pay.telegram_user_id == q.c.owner_id,
            pay.amount * 100 == r.c.amount_minor, eligible,
        )).where(q.c.edition == "digital", q.c.currency == "UAH", q.c.created_at >= begin,
                 q.c.created_at < end).limit(MAX_ORDERS + 1)
    )
    ll_stories = {}
    for identifier, story, owner, created, gross, paid_at in (await session.execute(ll_query)).all():
        target = row("little_legend", identifier, owner, created, None, gross=gross)
        target["paid_at"] = paid_at if gross is not None else None
        order_map[("little_legend", str(identifier))] = target
        ll_stories[(story, owner)] = target
    if len(order_map) > MAX_ORDERS:
        raise OverflowError("Too many orders")
    return order_map, ll_stories


async def collect(session, begin, end, now):
    order_map, ll_stories = await cohort_orders(session, begin, end, now)
    ids = [identifier for (product, identifier) in order_map if product != "little_legend"]
    if ids:
        logs = (await session.execute(select(
            AIGenerationLog.provider, AIGenerationLog.request_id, AIGenerationLog.product_type,
            AIGenerationLog.operation, AIGenerationLog.order_id, AIGenerationLog.user_id,
            AIGenerationLog.status, AIGenerationLog.cost_usd, AIGenerationLog.cost_uah,
        ).where(AIGenerationLog.order_id.in_(ids), AIGenerationLog.product_type.in_(("menu", "wallpaper")),
                AIGenerationLog.created_at < now).limit(MAX_OPERATIONS + 1))).all()
        if len(logs) > MAX_OPERATIONS:
            raise OverflowError("Too many operations")
        apply_costs(order_map, logs)
    if ll_stories:
        # Real confirmed charges, separate from writer estimates and from
        # locally converted UAH; only match the exact owner/story/job.
        jobs = (await session.execute(select(writer_jobs.c.job_id, writer_jobs.c.story_id,
                                             writer_jobs.c.owner_id, writer_jobs.c.payload)
                                      .where(writer_jobs.c.story_id.in_({story for story, _ in ll_stories}),
                                             writer_jobs.c.created_at < now).limit(MAX_OPERATIONS + 1))).all()
        if len(jobs) > MAX_OPERATIONS:
            raise OverflowError("Too many jobs")
        job_ids = [j.job_id for j in jobs]
        charges = {}
        if job_ids:
            charges = {(job, story, owner): cost for job, story, owner, cost in (
                await session.execute(select(cost_receipts.c.job_id, cost_receipts.c.story_id,
                                             cost_receipts.c.owner_id, func.sum(cost_receipts.c.amount_usd))
                                      .where(cost_receipts.c.job_id.in_(job_ids), cost_receipts.c.recorded_at < now)
                                      .group_by(cost_receipts.c.job_id, cost_receipts.c.story_id, cost_receipts.c.owner_id)
                                      )).all()}
        for job_id, story, owner, raw in jobs:
            target = ll_stories.get((story, owner))
            if target is None:
                continue
            job = WriterJob.model_validate_json(raw)
            if (job.job_id, job.story_id, job.owner_id) != (job_id, story, owner):
                raise ValueError("Invalid writer job")
            target["writer_retries"] = (target["writer_retries"] or 0) + max(0, job.attempt - 1)
            charge = charges.get((job_id, story, owner))
            if job.provider_dispatched_at is not None:
                target["operations"] += 1
                target["unreconciled_jobs"] = (target["unreconciled_jobs"] or 0) + int(charge is None)
            if valid_cost(charge):
                target["confirmed_usd"] = (target["confirmed_usd"] or ZERO) + charge
    return list(order_map.values())


def public_rows(rows, key):
    output = []
    for item in rows:
        result = {k: v for k, v in item.items() if k not in {"id", "owner", "created_at", "paid_at", "provider_sent_at"}}
        result["reference"] = opaque_ref(key, item["product"], item["id"])
        result["created_day"] = (item["created_at"].replace(tzinfo=UTC) if item["created_at"].tzinfo is None else item["created_at"]).astimezone(ZoneInfo("Europe/Kyiv")).date().isoformat()
        for field in ("gross_uah", "estimated_usd", "estimated_uah", "confirmed_usd"):
            if result[field] is not None:
                result[field] = format(result[field], "f")
        output.append(result)
    return sorted(output, key=lambda x: (x["created_day"], x["product"], x["reference"]), reverse=True)


@router.get(PATH)
async def export_order_economics(request: Request, response: Response, from_day: date, through_day: date):
    verify(request, f"from_day={from_day.isoformat()}&through_day={through_day.isoformat()}", path=PATH)
    now = datetime.now(UTC)
    try:
        begin, end = bounds(from_day, through_day, now)
    except ValueError:
        raise HTTPException(422, "Invalid order cohort period", headers=HEADERS) from None
    try:
        async with async_session_maker() as session:
            rows = await collect(session, begin, end, now)
    except OverflowError:
        raise HTTPException(422, "Order cohort too large; select a shorter period", headers=HEADERS) from None
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, "Order evidence unavailable", headers=HEADERS) from None
    response.headers.update(HEADERS)
    return {"version": 1, "product": "food_porn", "from_day": from_day.isoformat(),
            "through_day": through_day.isoformat(), "generated_at": now.isoformat(),
            "rows": public_rows(rows, os.environ["OMNI_ADMIN_FINANCE_READ_KEY"])}
