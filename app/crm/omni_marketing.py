"""Bounded, aggregate-only, read-only acquisition activity and verified paid orders."""

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import String, cast, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased

from app.crm.ad_drafts import CODE, MAX_DRAFTS
from app.crm.models import (
    AdCollageAttribution,
    AdDraft,
    AdGiftAttribution,
    AdMenuAttribution,
    AdStart,
    GiftFulfillment,
    GiftPaymentReceipt,
    GiftPurchase,
)
from app.crm.omni_finance import HEADERS, verify
from app.database.models import Customer, Menu, VideoStoryOrder, WallpaperOrder, WayForPayPayment
from app.database.session import async_session_maker

PATH = "/internal/omni/v1/marketing"
KYIV = ZoneInfo("Europe/Kyiv")
CHANNELS = {"instagram", "facebook", "telegram", "google", "other"}
OFFERINGS = {"menu", "kids_menu", "gift", "video", "little_legend"}
NOTES = (
    "activity_period_not_cohort",
    "existing_attribution_only",
    "menu_instagram_gifts_recent",
    "dated_verified_receipts_only",
    "undated_stars_excluded",
    "gross_not_net_refunds_unreconciled",
    "unsupported_products_not_attributed",
    "uah_xtr_only",
)
router = APIRouter(include_in_schema=False)


def bounds(from_day: date, through_day: date, now: datetime) -> tuple[datetime, datetime]:
    """Inclusive Kyiv calendar dates; partial today ends at report generation time."""
    if (from_day < date(2000, 1, 1) or through_day < from_day
            or (through_day - from_day).days >= 90
            or through_day > now.astimezone(KYIV).date()):
        raise ValueError("Invalid marketing report period")
    begin = datetime.combine(from_day, time.min, KYIV).astimezone(UTC)
    end = datetime.combine(through_day + timedelta(days=1), time.min, KYIV).astimezone(UTC)
    return begin, min(end, now)


def during(column, begin, end):
    return (column >= begin) & (column < end)


def live_attempt(attempt):
    return (
        attempt.test_mode.is_(False) & attempt.grants_entitlement.is_(True)
        & (attempt.amount > 0) & (attempt.currency == "UAH")
    )


def verified_attempt(attempt, begin, end):
    """The provider callback verified the receipt and stamped its actual payment time."""
    return live_attempt(attempt) & (attempt.status == "approved") & during(attempt.paid_at, begin, end)


def legacy_collage(order):
    # Bundle fulfillment creates an internal artwork order, not another purchase.
    return (
        ~select(GiftFulfillment.purchase_id).where(GiftFulfillment.wallpaper_order_id == order.id).exists()
        & (order.amount > 0)
    )


def unique_star_charge(order, *, kind):
    """A Telegram charge must not be reused by another order/product."""
    for model, name, attr in (
        (Menu, "menu", "payment_id"),
        (WallpaperOrder, "wallpaper", "payment_id"),
        (VideoStoryOrder, "video_story", "payment_reference"),
    ):
        other = aliased(model)
        query = select(other.id).where(
            other.payment_system == "telegram_stars", getattr(other, attr) == order.payment_id,
        )
        if name == kind:
            query = query.where(other.id != order.id)
        yield ~query.exists()


async def counts(session, begin, end, campaigns):
    codes = tuple(campaigns)
    menu_codes = tuple(key for key, row in campaigns.items() if row["offering"] in {"menu", "kids_menu"})
    gift_codes = tuple(key for key, row in campaigns.items() if row["offering"] in {"gift", "video"})
    starts, menu, collage, gift = AdStart, AdMenuAttribution, AdCollageAttribution, AdGiftAttribution
    pay, receipt = WayForPayPayment, GiftPaymentReceipt
    activity = await session.execute(
        select(starts.code, func.count().filter(during(starts.created_at, begin, end)),
               func.count().filter(during(starts.clicked_create_at, begin, end)))
        .where(starts.code.in_(codes), during(starts.created_at, begin, end)
               | during(starts.clicked_create_at, begin, end)).group_by(starts.code)
    )
    for code, start_count, action_count in activity:
        campaigns[code]["starts"] = int(start_count)
        campaigns[code]["actions"] = int(action_count)

    # Menu attribution is stamped at approval; gifts have no attribution
    # timestamp, so use the FIRST eligible live invoice (not the quote date).
    first_gift_invoice = (
        select(pay.reference_id.label("purchase_id"), func.min(pay.created_at).label("issued_at"))
        .join(GiftPurchase, GiftPurchase.id == pay.reference_id)
        .join(gift, gift.purchase_id == GiftPurchase.id)
        .where(pay.product == "gift_purchase", live_attempt(pay),
               pay.telegram_user_id == GiftPurchase.telegram_user_id,
               pay.amount == GiftPurchase.total_amount, pay.currency == GiftPurchase.currency,
               gift.code.in_(gift_codes)).group_by(pay.reference_id).subquery()
    )
    orders = (
        select(menu.code.label("code")).join(Menu, Menu.id == menu.menu_id)
        .where(menu.code.in_(menu_codes), during(menu.approved_at, begin, end))
        .union_all(
            select(collage.code).join(WallpaperOrder, WallpaperOrder.id == collage.order_id)
            .where(collage.code.in_(gift_codes), legacy_collage(WallpaperOrder),
                   during(WallpaperOrder.created_at, begin, end)),
            select(gift.code).join(first_gift_invoice, first_gift_invoice.c.purchase_id == gift.purchase_id)
            .where(gift.code.in_(gift_codes), during(first_gift_invoice.c.issued_at, begin, end)),
        ).subquery()
    )
    for code, total in await session.execute(select(orders.c.code, func.count()).group_by(orders.c.code)):
        campaigns[code]["orders"] = int(total)

    # Verified WayForPay entries must own the exact paid entitlement. A second
    # approved attempt on the same order, test payment, VIP donation, mismatched
    # owner/amount, and a quote without receipt cannot become paid sales.
    menu_payments = (
        select(menu.code.label("code"), pay.currency.label("currency"), pay.amount.label("amount"))
        .join(Menu, Menu.id == menu.menu_id)
        .join(Customer, Customer.id == Menu.customer_id)
        .join(pay, pay.order_reference == Menu.payment_id)
        .where(menu.code.in_(menu_codes), Menu.is_paid.is_(True), Menu.payment_system == "wayforpay",
               pay.product == "menu", pay.reference_id == cast(Menu.id, String),
               pay.telegram_user_id == Customer.telegram_user_id, pay.amount == Menu.price_amount,
               verified_attempt(pay, begin, end))
    )
    collage_payments = (
        select(collage.code, pay.currency, pay.amount)
        .join(WallpaperOrder, WallpaperOrder.id == collage.order_id)
        .join(pay, pay.order_reference == WallpaperOrder.payment_id)
        .where(collage.code.in_(gift_codes), legacy_collage(WallpaperOrder), WallpaperOrder.paid.is_(True),
               WallpaperOrder.payment_system == "wayforpay", pay.product == "wallpaper",
               pay.reference_id == cast(WallpaperOrder.id, String),
               pay.telegram_user_id == WallpaperOrder.telegram_user_id, pay.amount == WallpaperOrder.amount,
               verified_attempt(pay, begin, end))
    )
    gift_payments = (
        select(gift.code, pay.currency, pay.amount)
        .join(GiftPurchase, GiftPurchase.id == gift.purchase_id)
        .join(receipt, receipt.purchase_id == GiftPurchase.id)
        .join(pay, pay.order_reference == receipt.provider_payment_id)
        .where(gift.code.in_(gift_codes), GiftPurchase.status == "paid", receipt.provider == "wayforpay",
               receipt.amount == GiftPurchase.total_amount, receipt.currency == GiftPurchase.currency,
               pay.product == "gift_purchase", pay.reference_id == GiftPurchase.id,
               pay.telegram_user_id == GiftPurchase.telegram_user_id,
               pay.amount == receipt.amount, pay.currency == receipt.currency,
               verified_attempt(pay, begin, end))
    )
    cash = menu_payments.union_all(collage_payments, gift_payments).subquery()
    totals = defaultdict(dict)
    for code, currency, total, amount in await session.execute(
        select(cash.c.code, cash.c.currency, func.count(), func.sum(cash.c.amount))
        .group_by(cash.c.code, cash.c.currency)
    ):
        campaigns[code]["paid_orders"] += int(total)
        totals[code][currency] = int(amount * 100)

    # In the existing Stars implementation the paid order row is the persisted
    # verified Telegram receipt. Missing paid_at is NOT replaced by created_at.
    menu_stars = (
        select(menu.code.label("code"), Menu.stars_amount.label("stars"))
        .join(Menu, Menu.id == menu.menu_id).where(
            menu.code.in_(menu_codes), Menu.is_paid.is_(True), Menu.payment_system == "telegram_stars",
            Menu.payment_id.is_not(None), Menu.payment_id != "", Menu.stars_amount > 0,
            during(Menu.paid_at, begin, end), *unique_star_charge(Menu, kind="menu"),
        )
    )
    collage_stars = (
        select(collage.code, WallpaperOrder.stars_amount)
        .join(WallpaperOrder, WallpaperOrder.id == collage.order_id).where(
            collage.code.in_(gift_codes), legacy_collage(WallpaperOrder), WallpaperOrder.paid.is_(True),
            WallpaperOrder.payment_system == "telegram_stars", WallpaperOrder.payment_id.is_not(None),
            WallpaperOrder.payment_id != "", WallpaperOrder.stars_amount > 0,
            during(WallpaperOrder.paid_at, begin, end), *unique_star_charge(WallpaperOrder, kind="wallpaper"),
        )
    )
    stars = menu_stars.union_all(collage_stars).subquery()
    for code, total, amount in await session.execute(
        select(stars.c.code, func.count(), func.sum(stars.c.stars)).group_by(stars.c.code)
    ):
        campaigns[code]["paid_orders"] += int(total)
        totals[code]["XTR"] = int(amount)
    for code, values in totals.items():
        campaigns[code]["gross"] = [
            {"currency": currency, "minor": amount} for currency, amount in sorted(values.items())
        ]


async def report(session, begin, end):
    notes = list(NOTES)
    # Fetch only allowlisted metadata, never free-form titles, budgets,
    # hidden identifiers, notes, customer identities or individual receipts.
    rows = (await session.execute(
        select(AdDraft.code, AdDraft.channel, AdDraft.product, AdDraft.archived)
        .where(AdDraft.created_at < end)
        .order_by(AdDraft.archived, AdDraft.created_at.desc(), AdDraft.code).limit(MAX_DRAFTS + 1)
    )).all()
    if len(rows) > MAX_DRAFTS:
        notes.append("campaign_limit_reached")
    campaigns = {}
    for code, channel, offering, archived in rows[:MAX_DRAFTS]:
        if not CODE.fullmatch(code) or channel not in CHANNELS or offering not in OFFERINGS:
            if "invalid_campaign_metadata" not in notes:
                notes.append("invalid_campaign_metadata")
            continue
        campaigns[code] = {
            "code": code, "channel": channel, "offering": offering, "archived": bool(archived),
            "starts": 0, "actions": 0, "orders": 0, "paid_orders": 0, "gross": [],
        }
    if campaigns:
        await counts(session, begin, end, campaigns)
    return list(campaigns.values()), notes


@router.get(PATH)
async def export_marketing(request: Request, response: Response, from_day: date, through_day: date):
    verify(request, f"from_day={from_day.isoformat()}&through_day={through_day.isoformat()}", path=PATH)
    now = datetime.now(UTC)
    try:
        begin, end = bounds(from_day, through_day, now)
    except ValueError:
        raise HTTPException(422, "Invalid marketing report period", headers=HEADERS) from None
    try:
        async with async_session_maker() as session:
            campaigns, notes = await report(session, begin, end)
    except SQLAlchemyError:
        raise HTTPException(503, "Marketing data unavailable", headers=HEADERS) from None
    response.headers.update(HEADERS)
    return {
        "version": 1, "product": "food_porn", "from_day": from_day.isoformat(),
        "through_day": through_day.isoformat(), "generated_at": now.isoformat(),
        "campaigns": campaigns, "coverage": "existing_attribution", "note_codes": notes,
    }
