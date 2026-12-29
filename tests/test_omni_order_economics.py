import hashlib
import hmac
import time
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.crm import omni_order_economics as economics
from app.crm.models import GiftFulfillment, GiftPaymentReceipt, GiftPurchase
from app.database.models import (
    AIGenerationLog,
    Customer,
    Language,
    Menu,
    WallpaperOrder,
    WayForPayPayment,
)
from test_mini_crm import crm  # noqa: F401

KEY = "ab" * 32


def headers(query):
    stamp = str(int(time.time()))
    signature = hmac.new(KEY.encode(), f"{stamp}.GET.{economics.PATH}?{query}".encode(), hashlib.sha256).hexdigest()
    return {"X-Omni-Timestamp": stamp, "X-Omni-Signature": signature}


@pytest.mark.asyncio
async def test_order_cohort_exact_evidence(crm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(economics, "async_session_maker", crm.factory)
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    now = datetime.now(UTC)
    today = now.astimezone(ZoneInfo("Europe/Kyiv")).date()
    async with crm.engine.begin() as conn:
        await conn.exec_driver_sql(
            "CREATE TABLE little_legend_order_quotes (id INTEGER PRIMARY KEY, story_id INTEGER, owner_id INTEGER, "
            "edition TEXT, currency TEXT, price_minor INTEGER, created_at DATETIME)"
        )
        await conn.exec_driver_sql(
            "CREATE TABLE little_legend_payment_receipts (quote_id INTEGER PRIMARY KEY, owner_id INTEGER, "
            "provider TEXT, provider_reference TEXT, amount_minor INTEGER, currency TEXT, verified_at DATETIME)"
        )
    bundle = "12345678-1234-1234-1234-123456789abc"
    async with crm.factory() as session:
        session.add(Customer(id=1, telegram_user_id=9923, name="PRIVATE NAME", phone="PRIVATE PHONE",
                             language=Language.UK, country="Ukraine", city="Kyiv"))
        await session.flush()
        session.add_all([
            Menu(id=11, customer_id=1, status="completed", is_paid=True, payment_system="wayforpay",
                 payment_id="secret-reference", price_amount=Decimal("120"), paid_at=now, created_at=now),
            Menu(id=12, customer_id=1, status="failed", is_paid=False, created_at=now),
            Menu(id=13, customer_id=1, status="completed", is_paid=True, payment_system="vip_bypass", created_at=now),
            Menu(id=14, customer_id=1, status="paid", is_paid=True, payment_system="wayforpay",
                 payment_id="sandbox", price_amount=Decimal("999"), paid_at=now, created_at=now),
            WallpaperOrder(id=11, telegram_user_id=9923, amount=100, mobile_path="x", desktop_path="y", created_at=now),
            GiftPurchase(id=bundle, request_key="x", telegram_user_id=9923, product_choice="collage",
                         includes_collage=True, includes_video=False, currency="UAH", collage_amount=100,
                         video_amount=0, total_amount=100, goals=[], photo_paths=[], visual_style="dark",
                         status="paid", created_at=now),
            GiftFulfillment(purchase_id=bundle, wallpaper_order_id=11, status="completed"),
            GiftPaymentReceipt(purchase_id=bundle, provider="wayforpay", provider_payment_id="bundle-ref",
                               currency="UAH", amount=100, verified_at=now),
        ])
        for product, ref, payment_ref, amount, sandbox in [
            ("menu", "11", "secret-reference", 120, False),
            ("menu", "14", "sandbox", 999, True),
            ("gift_purchase", bundle, "bundle-ref", 100, False),
        ]:
            session.add(WayForPayPayment(telegram_user_id=9923, product=product, reference_id=ref,
                                         order_reference=payment_ref, checkout_token=payment_ref, amount=amount,
                                         currency="UAH", description="PRIVATE", status="approved",
                                         transaction_status="Approved", test_mode=sandbox,
                                         grants_entitlement=True, paid_at=now))
        for product, order_id, user, request, cost in [
            ("menu", "11", 9923, "request-a", "5"),
            ("menu", "11", 9923, "request-b", "6"),
            ("menu", "11", 1111, "wrong-owner", "100"),
            ("menu", "12", 9923, "request-c", "8"),
            ("menu", "12", 9923, "dupe", "99"),
            ("menu", "12", 9923, "dupe", "99"),
            ("wallpaper", bundle, 9923, "request-d", "9"),
            ("wallpaper", "11", 9923, "excluded-internal-artwork", "100"),
        ]:
            session.add(AIGenerationLog(user_id=user, model_name="model", product_type=product,
                                        order_id=order_id, request_id=request, cost_usd=Decimal(cost)/40,
                                        cost_uah=Decimal(cost), operation="test", created_at=now))
        await session.commit()
    query = f"from_day={today}&through_day={today}"
    path = f"{economics.PATH}?{query}"
    assert (await crm.client.get(path)).status_code == 403
    result = await crm.client.get(path, headers=headers(query))
    assert result.status_code == 200, result.text
    assert not any(x in result.text for x in ("PRIVATE", "secret-reference", bundle, "wrong-owner"))
    rows = {r["reference"]: r for r in result.json()["rows"]}
    assert len(rows) == 5
    paid = rows[economics.opaque_ref(KEY, "menu", "11")]
    assert Decimal(paid["gross_uah"]) == 120 and Decimal(paid["estimated_uah"]) == 11
    failed = rows[economics.opaque_ref(KEY, "menu", "12")]
    assert failed["gross_uah"] is None and Decimal(failed["estimated_uah"]) == 8 and failed["duplicate_logs"] == 2
    vip = rows[economics.opaque_ref(KEY, "menu", "13")]
    assert vip["payment"] == "free" and vip["estimated_uah"] is None
    assert rows[economics.opaque_ref(KEY, "menu", "14")]["gross_uah"] is None
    gift = rows[economics.opaque_ref(KEY, "gift", bundle)]
    assert Decimal(gift["gross_uah"]) == 100 and Decimal(gift["estimated_uah"]) == 9


@pytest.mark.asyncio
async def test_little_legend_keeps_confirmed_usd_and_retry_evidence_separate(crm, monkeypatch):  # noqa: F811
    import json

    monkeypatch.setattr(economics, "async_session_maker", crm.factory)
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    now = datetime.now(UTC)
    day = now.astimezone(ZoneInfo("Europe/Kyiv")).date()
    async with crm.engine.begin() as conn:
        await conn.exec_driver_sql("CREATE TABLE little_legend_order_quotes (id INTEGER, story_id INTEGER, owner_id INTEGER, "
                                   "edition TEXT, currency TEXT, price_minor INTEGER, created_at DATETIME)")
        await conn.exec_driver_sql("CREATE TABLE little_legend_payment_receipts (quote_id INTEGER, owner_id INTEGER, "
                                   "provider TEXT, provider_reference TEXT, amount_minor INTEGER, currency TEXT, verified_at DATETIME)")
        await conn.exec_driver_sql("CREATE TABLE little_legend_writer_jobs (job_id TEXT, story_id INTEGER, owner_id INTEGER, "
                                   "payload TEXT, created_at DATETIME)")
        await conn.exec_driver_sql("CREATE TABLE little_legend_ai_cost_receipts (job_id TEXT, story_id INTEGER, owner_id INTEGER, "
                                   "amount_usd NUMERIC, recorded_at DATETIME)")
        timestamp = now.replace(tzinfo=None).isoformat(sep=" ")
        await conn.exec_driver_sql("INSERT INTO little_legend_order_quotes VALUES (4, 8, 23, 'digital', 'UAH', 10000, ?)", (timestamp,))
        await conn.exec_driver_sql("INSERT INTO little_legend_payment_receipts VALUES (4,23,'wayforpay','book-ref',10000,'UAH',?)", (timestamp,))
        for job, attempt in (("job-0001", 1), ("job-0002", 3)):
            data = json.dumps({"job_id": job, "story_id": 8, "owner_id": 23, "scene_id": "chapter",
                               "expected_revision": 1, "estimated_cost_usd": 0.6, "status": "completed",
                               "attempt": attempt, "provider_dispatched_at": now.isoformat()})
            await conn.exec_driver_sql("INSERT INTO little_legend_writer_jobs VALUES (?,8,23,?,?)", (job, data, timestamp))
        await conn.exec_driver_sql("INSERT INTO little_legend_ai_cost_receipts VALUES ('job-0001',8,23,0.25,?)", (timestamp,))
        await conn.exec_driver_sql("INSERT INTO little_legend_ai_cost_receipts VALUES ('job-0002',8,99,99.00,?)", (timestamp,))
    async with crm.factory() as session:
        session.add(WayForPayPayment(telegram_user_id=23, product="little_legend", reference_id="4",
                                     order_reference="book-ref", checkout_token="book-ref", amount=100, currency="UAH",
                                     description="secret", status="approved", transaction_status="Approved",
                                     test_mode=False, grants_entitlement=True, paid_at=now))
        await session.commit()
    query = f"from_day={day}&through_day={day}"
    result = await crm.client.get(f"{economics.PATH}?{query}", headers=headers(query))
    assert result.status_code == 200, result.text
    row = result.json()["rows"][0]
    assert row["product"] == "little_legend" and Decimal(row["gross_uah"]) == 100
    assert Decimal(row["confirmed_usd"]) == Decimal("0.25")
    assert row["estimated_uah"] is None and row["writer_retries"] == 2 and row["unreconciled_jobs"] == 1
    assert "book-ref" not in result.text and "chapter" not in result.text
