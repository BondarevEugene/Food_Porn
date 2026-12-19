"""Bounded, read-only Food_Porn operations counters for its paired OmniFactory."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import String, and_, cast, func, literal, or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.crm.models import GiftFulfillment, GiftPaymentReceipt, GiftPurchase
from app.database.models import Customer, Menu, MenuStatus, WallpaperOrder, WayForPayPayment
from app.database.session import async_session_maker
from app.little_legend.production_effect_ledger import EffectKind, EffectStatus, production_effects

PATH = "/internal/omni/v1/attention"
DOMAIN = "omni.food-porn.attention.v1"
HEADERS = {"Cache-Control": "private, no-store"}
HEX = re.compile(r"[0-9a-f]{64}")
STAMP = re.compile(r"[0-9]{10}")
router = APIRouter(include_in_schema=False)


def verify(request: Request, *, path: str = PATH, domain: str = DOMAIN) -> None:
    settings = get_settings()
    secret = settings.omni_fleet_ingest_secret.get_secret_value()
    # Restrict access to the agreed directly paired destination, not an old fleet credential.
    if (settings.omni_fleet_crm_url.strip().rstrip("/") != "https://omnifactory.up.railway.app"
            or settings.omni_fleet_bot_key != "food_porn" or not HEX.fullmatch(secret)):
        raise HTTPException(404, "Attention source disabled", headers=HEADERS)
    stamp = request.headers.get("X-Omni-Timestamp", "")
    sig = request.headers.get("X-Omni-Signature", "")
    if (request.scope["query_string"] or not STAMP.fullmatch(stamp)
            or abs(int(time.time()) - int(stamp)) > 60 or not HEX.fullmatch(sig)):
        raise HTTPException(403, "Denied", headers=HEADERS)
    valid = hmac.new(secret.encode(), f"{domain}.{stamp}.GET.{path}".encode(), hashlib.sha256)
    if not hmac.compare_digest(sig, valid.hexdigest()):
        raise HTTPException(403, "Denied", headers=HEADERS)


def overdue_payment_conditions(now: datetime):
    current_menu = select(Menu.id).join(Customer, Customer.id == Menu.customer_id).where(
        cast(Menu.id, String) == WayForPayPayment.reference_id,
        Customer.telegram_user_id == WayForPayPayment.telegram_user_id,
        Menu.is_paid.is_(True), Menu.payment_system == "wayforpay",
        Menu.payment_id == WayForPayPayment.order_reference,
    ).exists()
    current_collage = select(WallpaperOrder.id).where(
        cast(WallpaperOrder.id, String) == WayForPayPayment.reference_id,
        WallpaperOrder.telegram_user_id == WayForPayPayment.telegram_user_id,
        WallpaperOrder.paid.is_(True), WallpaperOrder.payment_system == "wayforpay",
        WallpaperOrder.payment_id == WayForPayPayment.order_reference,
    ).exists()
    return (
        WayForPayPayment.status == "approved", WayForPayPayment.test_mode.is_(False),
        WayForPayPayment.grants_entitlement.is_(True), WayForPayPayment.delivery_due_at.is_not(None),
        WayForPayPayment.delivery_sent_at.is_(None), WayForPayPayment.paid_at <= now - timedelta(minutes=15),
        or_(and_(WayForPayPayment.product == "menu", current_menu),
            and_(WayForPayPayment.product == "wallpaper", current_collage)),
    )


def failed_menu_conditions(now: datetime):
    return Menu.status == MenuStatus.FAILED.value, Menu.updated_at >= now - timedelta(days=7)


async def order_recovery(session, *, queue: str, page: int, now: datetime) -> dict:
    """Owner-only drill-down for exactly the same predicates as the fleet counters."""
    if queue == "payments":
        source = select(
            WayForPayPayment.reference_id.label("id"),
            WayForPayPayment.product.label("product"),
            WayForPayPayment.paid_at.label("since"),
            WayForPayPayment.id.label("sort_id"),
        ).where(*overdue_payment_conditions(now))
    elif queue == "menu":
        source = select(
            cast(Menu.id, String).label("id"),
            literal("menu").label("product"),
            Menu.updated_at.label("since"),
            Menu.id.label("sort_id"),
        ).where(*failed_menu_conditions(now))
    else:
        raise ValueError("Unknown recovery queue")
    rows = source.subquery()
    total = await session.scalar(select(func.count()).select_from(rows))
    values = (await session.execute(
        select(rows.c.id, rows.c.product, rows.c.since).order_by(rows.c.since, rows.c.sort_id)
        .offset((page - 1) * 25).limit(25)
    )).mappings().all()
    return {
        "items": [
            {"id": row["id"], "product": "gift" if queue == "payments" and row["product"] == "wallpaper" else "menu",
             "since": row["since"].isoformat()}
            for row in values
        ],
        "total": total or 0, "page": page, "limit": 25,
    }


async def counts(session, *, now: datetime) -> dict[str, int]:
    overdue = select(func.count()).select_from(WayForPayPayment).where(
        *overdue_payment_conditions(now),
    ).scalar_subquery().label("wayforpay_overdue")
    failed_menu = select(func.count()).select_from(Menu).where(
        *failed_menu_conditions(now),
    ).scalar_subquery().label("menu_failed_7d")
    failed_gift = select(func.count()).select_from(GiftFulfillment).join(
        GiftPurchase, GiftPurchase.id == GiftFulfillment.purchase_id,
    ).join(
        GiftPaymentReceipt, GiftPaymentReceipt.purchase_id == GiftPurchase.id,
    ).where(
        GiftPurchase.status == "paid", GiftPaymentReceipt.provider == "wayforpay",
        GiftPaymentReceipt.amount == GiftPurchase.total_amount, GiftPaymentReceipt.currency == GiftPurchase.currency,
        GiftFulfillment.status == "ready", GiftFulfillment.last_error.is_not(None),
    ).scalar_subquery().label("gift_delivery_error")
    ledger = production_effects.c
    books = select(func.count(func.distinct(ledger.story_id))).select_from(production_effects).where(
        ledger.kind == EffectKind.TELEGRAM_PDF.value,
        or_(ledger.status == EffectStatus.UNCERTAIN.value,
            and_(ledger.status == EffectStatus.DISPATCHED.value, ledger.updated_at <= now - timedelta(minutes=15))),
    ).scalar_subquery().label("book_delivery_review")
    values = (await session.execute(select(overdue, failed_menu, failed_gift, books))).mappings().one()
    return {key: int(value) for key, value in values.items()}


async def passport_summary(session, *, now: datetime) -> dict:
    """Aggregate creation cohort; 'ready' is a state, not proof of delivery."""
    created, ready = (await session.execute(
        select(
            func.count(Menu.id),
            func.count(Menu.id).filter(Menu.status == MenuStatus.COMPLETED.value),
        ).where(Menu.created_at >= now - timedelta(days=7), Menu.created_at <= now)
    )).one()
    commit = os.getenv("RAILWAY_GIT_COMMIT_SHA", "")
    deployment = os.getenv("RAILWAY_DEPLOYMENT_ID", "")
    return {
        "menus_7d": {"created": int(created), "ready": int(ready)},
        "build": {
            "git_sha": commit if re.fullmatch(r"[a-f0-9]{40}", commit) else None,
            "deployment_id": deployment if re.fullmatch(
                r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", deployment
            ) else None,
        },
    }


@router.get(PATH)
async def export_attention(request: Request, response: Response):
    verify(request)
    now = datetime.now(UTC)
    response.headers.update(HEADERS)
    try:
        async with async_session_maker() as session:
            data = await counts(session, now=now)
            passport = await passport_summary(session, now=now)
    except SQLAlchemyError:
        raise HTTPException(503, "Attention data unavailable", headers=HEADERS) from None
    return {"version": 1, "bot_key": "food_porn", "generated_at": now.isoformat(), "counts": data, "passport": passport}
