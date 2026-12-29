"""Bounded, read-only quality evidence using the same order and payment identity as finance."""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.crm.menu_operations import RESEND_CONFIRMED, RESEND_REQUEST, RETRY
from app.crm.models import Audit, DailyQualitySignal, GiftFulfillment, GiftPurchase
from app.crm.omni_finance import HEADERS, verify
from app.crm.omni_marketing import bounds
from app.crm.omni_order_economics import cohort_orders, opaque_ref
from app.crm.quality_signals import EVENTS, KYIV
from app.database.models import Customer, FileKind, GeneratedFile, Menu
from app.database.session import async_session_maker
from app.little_legend.fulfillment_queue import fulfillment_jobs

PATH = "/internal/omni/v1/order-quality"
router = APIRouter(include_in_schema=False)


def aware(value):
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def elapsed(start, end):
    start, end = aware(start), aware(end)
    return int((end - start).total_seconds()) if start is not None and end is not None and end >= start else None


def valid_time(value, start, now):
    value = aware(value)
    return value if value is not None and aware(start) <= value <= now else None


def set_delivery(target, *, confirmed, uncertain, now, timed=True):
    latest = valid_time(confirmed, target["created_at"], now)
    if latest:
        target["delivery"] = "confirmed"
        target["ready_evidence"] = True
        if timed and target["paid_age_seconds"] is not None:
            target["payment_to_delivery_seconds"] = elapsed(target["paid_at"], latest)
    elif uncertain:
        target["delivery"] = "uncertain"


async def collect_quality(session, begin, end, now, from_day, through_day):
    orders, _ = await cohort_orders(session, begin, end, now)
    for target in orders.values():
        target.update(ready_evidence=False, delivery="no_evidence", problem="none",
                      payment_to_delivery_seconds=None, retries=None,
                      paid_age_seconds=elapsed(valid_time(target.get("paid_at"), target["created_at"], now), now))
    menu_ids = [int(identifier) for product, identifier in orders if product == "menu"]
    if menu_ids:
        files = defaultdict(set)
        for mid, kind in (await session.execute(select(GeneratedFile.menu_id, GeneratedFile.kind)
                .where(GeneratedFile.menu_id.in_(menu_ids),
                       GeneratedFile.kind.in_((FileKind.PRINT_PDF, FileKind.RECIPE_SHEET)),
                       GeneratedFile.created_at < now).distinct())).all():
            files[mid].add(kind)
        # Select only the numeric order projection and action metadata, not actor or JSON content.
        audit_id = Audit.details["menu_id"].as_integer()
        actions = {}
        for mid, action, count, first, last in (await session.execute(
            select(audit_id, Audit.action, func.count(), func.min(Audit.created_at), func.max(Audit.created_at))
            .where(audit_id.in_(menu_ids), Audit.action.in_((RETRY, RESEND_REQUEST, RESEND_CONFIRMED)),
                   Audit.created_at <= now).group_by(audit_id, Audit.action)
        )).all():
            actions[(mid, action)] = (count, aware(first), aware(last))
        for mid, status, updated, lease in (await session.execute(select(
            Menu.id, Menu.status, Menu.updated_at, Menu.processing_lease_until,
        ).where(Menu.id.in_(menu_ids)))).all():
            target = orders[("menu", str(mid))]
            status = str(status).lower()
            target["ready_evidence"] = {FileKind.PRINT_PDF, FileKind.RECIPE_SHEET} <= files[mid]
            target["retries"] = actions.get((mid, RETRY), (0, None, None))[0]
            sent = actions.get((mid, RESEND_CONFIRMED), (0, None, None))
            requested = actions.get((mid, RESEND_REQUEST), (0, None, None))[2]
            # First confirmed send, not the time of a later manual resend.
            confirmation = min(filter(None, (aware(target.get("provider_sent_at")), sent[1])), default=None)
            uncertain = requested is not None and (sent[2] is None or requested > sent[2])
            set_delivery(target, confirmed=confirmation, uncertain=uncertain, now=now)
            if uncertain:
                target["problem"] = "delivery_review"
            elif status in {"failed", "partial_success"}:
                target["problem"] = "production_failure"
            elif status == "queued" and aware(updated) < now - timedelta(minutes=15) and (
                    lease is None or aware(lease) <= now):
                target["problem"] = "stale_queue"
    gift_ids = [identifier for product, identifier in orders if product == "gift"]
    if gift_ids:
        f, g = GiftFulfillment, GiftPurchase
        for purchase_id, status, updated, collage, video, needs_collage, needs_video, error in (
            await session.execute(select(f.purchase_id, f.status, f.updated_at, f.collage_sent, f.video_sent,
                                         g.includes_collage, g.includes_video, f.last_error.is_not(None))
                                  .join(g, g.id == f.purchase_id).where(f.purchase_id.in_(gift_ids)))
        ).all():
            target = orders[("gift", purchase_id)]
            target["ready_evidence"] = status in {"ready", "delivering", "delivered"}
            delivered = status == "delivered" and (needs_collage or needs_video) and (
                not needs_collage or collage) and (not needs_video or video)
            # Gift updated_at is a mutable projection; not an immutable latency timestamp.
            set_delivery(target, confirmed=updated if delivered else None,
                         uncertain=status == "delivering" or (status == "delivered" and not delivered),
                         now=now, timed=False)
            if status == "failed":
                target["problem"] = "production_failure"
            elif status == "delivering" and aware(updated) < now - timedelta(minutes=20):
                target["problem"] = "delivery_review"
            elif status == "processing" and aware(updated) < now - timedelta(minutes=20):
                target["problem"] = "stale_queue"
            elif status == "ready" and error:
                target["problem"] = "delivery_review"
            elif status == "delivered" and not delivered:
                target["problem"] = "delivery_review"
    ll_ids = [int(identifier) for product, identifier in orders if product == "little_legend"]
    if ll_ids:
        f = fulfillment_jobs.c
        for quote, owner, status, asset, lease, attempts, started, delivered, telegram_id in (
            await session.execute(select(f.quote_id, f.owner_id, f.status, f.asset_key.is_not(None),
                                         f.lease_expires_at, f.lease_attempts, f.delivery_started_at,
                                         f.delivered_at, f.telegram_message_id).where(f.quote_id.in_(ll_ids)))
        ).all():
            target = orders[("little_legend", str(quote))]
            if target["owner"] != owner:
                continue
            target["retries"] = max(0, attempts - 1)
            target["ready_evidence"] = status == "ready" and asset
            proof = delivered if telegram_id is not None and telegram_id > 0 else None
            uncertain = (started is not None or delivered is not None) and proof is None
            set_delivery(target, confirmed=proof, uncertain=uncertain, now=now)
            if uncertain:
                target["problem"] = "delivery_review"
            elif status in {"failed", "blocked"}:
                target["problem"] = "production_failure"
            elif status == "processing" and lease is not None and aware(lease) < now:
                target["problem"] = "stale_queue"
    # Registration cohort: unique new customer records in the same interval,
    # orders created within that interval; subsequent evidence observed now.
    # Start counters are separate event counts and cannot be attributed to people.
    cohort_count = await session.scalar(select(func.count()).select_from(Customer).where(
        Customer.created_at >= begin, Customer.created_at < end))
    owners = {r["owner"] for r in orders.values()}
    registered = set()
    if owners:
        registered = set((await session.scalars(select(Customer.telegram_user_id).where(
            Customer.telegram_user_id.in_(owners), Customer.created_at >= begin, Customer.created_at < end))).all())
    paid = {o["owner"] for o in orders.values() if o["owner"] in registered and o["payment"] in {"uah", "stars"}}
    delivered = {o["owner"] for o in orders.values() if o["owner"] in registered and o["payment"] in {"uah", "stars"}
                 and o["delivery"] == "confirmed"}
    raw_signals = (await session.execute(select(DailyQualitySignal.day, DailyQualitySignal.event, DailyQualitySignal.count)
                                        .where(DailyQualitySignal.day >= from_day, DailyQualitySignal.day <= through_day,
                                               DailyQualitySignal.event.in_(EVENTS)))).all()
    signals = [{"day": day.isoformat(), "event": event, "count": count} for day, event, count in raw_signals]
    public = []
    for item in orders.values():
        public.append({
            "reference": opaque_ref(os.environ["OMNI_ADMIN_FINANCE_READ_KEY"], item["product"], item["id"]),
            "created_day": aware(item["created_at"]).astimezone(KYIV).date().isoformat(),
            "product": item["product"], "payment": item["payment"], "ready_evidence": item["ready_evidence"],
            "delivery": item["delivery"], "problem": item["problem"], "retries": item["retries"],
            "paid_age_seconds": item["paid_age_seconds"], "payment_to_delivery_seconds": item["payment_to_delivery_seconds"],
        })
    return {"rows": public, "signals": signals, "registration": {"new": cohort_count or 0, "with_order": len(registered),
            "paid": len(paid), "delivered": len(delivered)}}


@router.get(PATH)
async def export_quality(request: Request, response: Response, from_day: date, through_day: date):
    verify(request, f"from_day={from_day.isoformat()}&through_day={through_day.isoformat()}", path=PATH)
    now = datetime.now(UTC)
    try:
        begin, end = bounds(from_day, through_day, now)
    except ValueError:
        raise HTTPException(422, "Invalid quality cohort period", headers=HEADERS) from None
    try:
        async with async_session_maker() as session:
            snapshot = await collect_quality(session, begin, end, now, from_day, through_day)
    except OverflowError:
        raise HTTPException(422, "Order cohort too large; select a shorter period", headers=HEADERS) from None
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, "Quality evidence unavailable", headers=HEADERS) from None
    response.headers.update(HEADERS)
    return {"version": 1, "product": "food_porn", "from_day": from_day.isoformat(),
            "through_day": through_day.isoformat(), "generated_at": now.isoformat(), **snapshot}
