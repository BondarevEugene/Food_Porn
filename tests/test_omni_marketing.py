"""The live Mini CRM entry point exports aggregate activity and verified sales only."""

import hashlib
import hmac
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.crm import omni_marketing as m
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
from app.database.models import Customer, Menu, WallpaperOrder, WayForPayPayment
from test_mini_crm import crm  # noqa: F401

KEY = "ac" * 32
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
FIRST = "2026-12-12"
BEGIN = datetime(2026, 12, 11, 22, tzinfo=UTC)
END = BEGIN + timedelta(days=1)
BEFORE = BEGIN - timedelta(minutes=1)
MENU = "menu123456789012"
GIFT = "gift123456789012"
ARCHIVED = "arch123456789012"
LILA = "book123456789012"
QUERY = f"from_day={FIRST}&through_day={FIRST}"


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz else NOW.replace(tzinfo=None)


def sign(query, stamp=None, path=m.PATH):
    stamp = stamp or str(int(time.time()))
    text = f"{stamp}.GET.{path}?{query}".encode()
    return {"X-Omni-Timestamp": stamp, "X-Omni-Signature": hmac.new(KEY.encode(), text, hashlib.sha256).hexdigest()}


def setup(crm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(m, "datetime", Clock)
    monkeypatch.setattr(m, "async_session_maker", crm.factory)
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)


@pytest.mark.asyncio
async def test_period_and_authentication(crm, monkeypatch):  # noqa: F811
    setup(crm, monkeypatch)
    path = f"{m.PATH}?{QUERY}"
    monkeypatch.delenv("OMNI_ADMIN_FINANCE_READ_KEY")
    assert (await crm.client.get(path, headers=sign(QUERY))).status_code == 503
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    assert (await crm.client.get(path)).status_code == 403
    assert (await crm.client.get(path, headers=sign(QUERY, str(int(time.time()) - 61)))).status_code == 403
    swapped = f"through_day={FIRST}&from_day={FIRST}"
    assert (await crm.client.get(f"{m.PATH}?{swapped}", headers=sign(swapped))).status_code == 403
    assert (await crm.client.get(f"{path}&other=1", headers=sign(QUERY))).status_code == 403
    assert (await crm.client.get(path, headers=sign(QUERY, path="/internal/omni/v1/finance"))).status_code == 403
    for query in (
        "from_day=2026-12-13&through_day=2026-12-12",
        "from_day=2026-10-01&through_day=2026-12-30",
        "from_day=2026-09-12&through_day=2026-12-12",
        "from_day=2026-12-28&through_day=2026-12-29",
    ):
        assert (await crm.client.get(f"{m.PATH}?{query}", headers=sign(query))).status_code == 422
    assert (await crm.client.post(path, headers=sign(QUERY))).status_code == 405
    result = await crm.client.get(path, headers=sign(QUERY))
    assert result.status_code == 200
    assert result.json()["campaigns"] == []
    assert result.headers["cache-control"] == "private, no-store"


def test_kyiv_bounds_and_current_day_partial():
    assert m.bounds(date(2026, 12, 12), date(2026, 12, 12), NOW) == (BEGIN, END)
    assert m.bounds(date(2026, 12, 28), date(2026, 12, 28), NOW)[1] == NOW
    # Local spring daylight-saving day is 23 hours, not a UTC day.
    begin, end = m.bounds(date(2026, 3, 29), date(2026, 3, 29), NOW)
    assert end - begin == timedelta(hours=23)


def attempt(ref, identifier, *, product="menu", owner=991, amount="12.34", currency="UAH",
            created=BEFORE, paid=BEGIN, status="approved", test=False, grant=True):
    return WayForPayPayment(
        telegram_user_id=owner, product=product, reference_id=str(identifier),
        order_reference=ref, checkout_token="token_" + ref, amount=Decimal(amount),
        currency=currency, description="private receipt description", status=status,
        test_mode=test, grants_entitlement=grant, created_at=created, paid_at=paid,
    )


def menu(identifier, ref, *, kind="wayforpay", paid=True, stars=None, stamp=BEGIN):
    return Menu(
        id=identifier, customer_id=1, is_paid=paid, status="paid" if paid else "waiting_for_payment",
        payment_system=kind, payment_id=ref, price_amount=Decimal("12.34"), stars_amount=stars,
        paid_at=stamp, created_at=BEFORE,
    )


def collage(identifier, ref, *, kind="wayforpay", paid=True, stars=None, stamp=BEGIN):
    return WallpaperOrder(
        id=identifier, telegram_user_id=991, paid=paid, payment_system=kind, payment_id=ref,
        amount=Decimal("12.34"), mobile_path="/private/a", desktop_path="/private/b",
        stars_amount=stars, paid_at=stamp, created_at=BEGIN,
    )


@pytest.mark.asyncio
async def test_actual_activity_and_verified_receipts_only(crm, monkeypatch):  # noqa: F811
    setup(crm, monkeypatch)
    async with crm.factory() as session:
        session.add(Customer(id=1, telegram_user_id=991, name="private name", phone="private phone",
                             country="UA", city="Kyiv"))
        for code, channel, offering, archived in (
            (MENU, "instagram", "menu", False), (GIFT, "telegram", "gift", False),
            (ARCHIVED, "facebook", "video", True), (LILA, "google", "little_legend", False),
            ("bad", "bad", "bad", False),
        ):
            session.add(AdDraft(code=code, title="private campaign title", note="private notes",
                                audience="private audience", budget_uah=Decimal("200.00"),
                                channel=channel, product=offering, created_at=BEFORE, archived=archived))
        await session.flush()
        session.add_all([
            AdStart(code=MENU, visitor_hash="a"*64, created_at=BEGIN, clicked_create_at=BEGIN),
            AdStart(code=MENU, visitor_hash="b"*64, created_at=BEFORE, clicked_create_at=BEGIN),
            AdStart(code=MENU, visitor_hash="c"*64, created_at=END, clicked_create_at=END),
            AdStart(code=ARCHIVED, visitor_hash="d"*64, created_at=BEGIN),
        ])
        # A paid prior approval is counted by its receipt date, not approval date.
        cases = [
            (menu(1, "real"), attempt("real", 1), BEFORE),
            (menu(2, "sandbox"), attempt("sandbox", 2, test=True), BEGIN),
            (menu(3, "wrong-owner"), attempt("wrong-owner", 3, owner=992), BEGIN),
            (menu(4, "wrong-amount"), attempt("wrong-amount", 4, amount="100.00"), BEGIN),
            (menu(5, "vip", kind="vip_bypass"), attempt("vip", 5, grant=False), BEGIN),
            (menu(6, "missing-receipt"), None, BEGIN),
            (menu(7, "outside"), attempt("outside", 7, paid=END), BEGIN),
            (menu(8, "stars", kind="telegram_stars", stars=20), None, BEGIN),
            (menu(9, "undated", kind="telegram_stars", stars=30, stamp=None), None, BEGIN),
            (menu(10, "duplicate-stars", kind="telegram_stars", stars=50), None, BEGIN),
            (menu(11, "duplicate-stars", kind="telegram_stars", stars=50), None, BEGIN),
            (menu(12, "wrong-currency"), attempt("wrong-currency", 12, currency="USD"), BEGIN),
        ]
        for order, receipt, approved in cases:
            session.add(order)
            if receipt is not None:
                session.add(receipt)
            session.add(AdMenuAttribution(menu_id=order.id, code=MENU, approved_at=approved))
        session.add(attempt("retry-real-second", 1, amount="12.34"))

        # Legacy collage and modern immutable quote/receipt may coexist; the
        # resulting bundle artwork is not a second sale or order.
        session.add_all([
            collage(1, "collage-cash"), collage(2, "collage-stars", kind="telegram_stars", stars=15),
            collage(3, "internal-bundle", kind="gift_purchase"),
            attempt("collage-cash", 1, product="wallpaper"),
        ])
        for identifier in (1, 2, 3):
            session.add(AdCollageAttribution(order_id=identifier, code=GIFT))

        for identifier in ("verified-gift", "unpaid-gift", "test-gift", "mismatched-gift"):
            session.add(GiftPurchase(
                id=identifier, request_key="private-" + identifier, telegram_user_id=991,
                product_choice="collage", includes_collage=True, includes_video=False,
                collage_amount=Decimal("12.34"), video_amount=0, total_amount=Decimal("12.34"),
                goals=[], photo_paths=[], visual_style="dark", created_at=BEFORE,
                status="quoted" if identifier == "unpaid-gift" else "paid",
            ))
            session.add(AdGiftAttribution(purchase_id=identifier, code=GIFT))
        session.add_all([
            GiftFulfillment(purchase_id="verified-gift", wallpaper_order_id=3),
            GiftPaymentReceipt(purchase_id="verified-gift", provider="wayforpay",
                               provider_payment_id="bundle-paid", amount=Decimal("12.34"), currency="UAH"),
            GiftPaymentReceipt(purchase_id="mismatched-gift", provider="wayforpay",
                               provider_payment_id="bundle-bad", amount=Decimal("99.99"), currency="UAH"),
            attempt("bundle-first", "verified-gift", product="gift_purchase", status="failed", paid=None),
            attempt("bundle-paid", "verified-gift", product="gift_purchase", created=BEGIN),
            attempt("bundle-unpaid", "unpaid-gift", product="gift_purchase", created=BEGIN, status="pending", paid=None),
            attempt("bundle-test", "test-gift", product="gift_purchase", created=BEGIN, test=True),
            attempt("bundle-bad", "mismatched-gift", product="gift_purchase", created=BEGIN),
        ])
        await session.commit()
    response = await crm.client.get(f"{m.PATH}?{QUERY}", headers=sign(QUERY))
    assert response.status_code == 200, response.text
    for private in ("private name", "private phone", "private campaign title", "private notes",
                    "private audience", "private receipt description", "bundle-paid", "duplicate-stars",
                    "collage-cash", "private/a", "visitor_hash", "payment_id"):
        assert private not in response.text
    data = response.json()
    assert set(data) == {"version", "product", "from_day", "through_day", "generated_at",
                         "campaigns", "coverage", "note_codes"}
    assert data["version"] == 1 and data["product"] == "food_porn"
    assert data["coverage"] == "existing_attribution"
    assert data["generated_at"] == NOW.isoformat()
    assert "invalid_campaign_metadata" in data["note_codes"]
    campaigns = {row["code"]: row for row in data["campaigns"]}
    assert campaigns[MENU] == {
        "code": MENU, "channel": "instagram", "offering": "menu", "archived": False,
        "starts": 1, "actions": 2, "orders": 11, "paid_orders": 2,
        "gross": [{"currency": "UAH", "minor": 1234}, {"currency": "XTR", "minor": 20}],
    }
    assert campaigns[GIFT] == {
        "code": GIFT, "channel": "telegram", "offering": "gift", "archived": False,
        "starts": 0, "actions": 0, "orders": 4, "paid_orders": 3,
        "gross": [{"currency": "UAH", "minor": 2468}, {"currency": "XTR", "minor": 15}],
    }
    assert campaigns[ARCHIVED]["archived"] and campaigns[ARCHIVED]["starts"] == 1
    assert campaigns[LILA]["paid_orders"] == 0


@pytest.mark.asyncio
async def test_campaign_cap_is_visible(crm, monkeypatch):  # noqa: F811
    setup(crm, monkeypatch)
    async with crm.factory() as session:
        session.add_all([
            AdDraft(code=f"{i:016d}", title="private", channel="telegram",
                    product="menu", created_at=BEFORE)
            for i in range(101)
        ])
        await session.commit()
    response = await crm.client.get(f"{m.PATH}?{QUERY}", headers=sign(QUERY))
    assert response.status_code == 200
    assert len(response.json()["campaigns"]) == 100
    assert "campaign_limit_reached" in response.json()["note_codes"]
