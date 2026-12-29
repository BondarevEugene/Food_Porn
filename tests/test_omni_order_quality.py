import hashlib
import hmac
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message, User

from app.crm import omni_order_quality as quality
from app.crm.models import Audit, GiftFulfillment, GiftPaymentReceipt, GiftPurchase
from app.crm.quality_signals import KYIV, QualitySignals, record, signal
from app.database.models import Customer, FileKind, GeneratedFile, Language, Menu, WayForPayPayment
from test_mini_crm import crm  # noqa: F401

KEY = "ab" * 32


def signed(query):
    stamp = str(int(time.time()))
    return {"X-Omni-Timestamp": stamp, "X-Omni-Signature": hmac.new(
        KEY.encode(), f"{stamp}.GET.{quality.PATH}?{query}".encode(), hashlib.sha256).hexdigest()}


@pytest.mark.asyncio
async def test_quality_confirmations_not_generated_status(crm, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    monkeypatch.setattr(quality, "async_session_maker", crm.factory)
    now = datetime.now(UTC)
    day = now.astimezone(KYIV).date()
    # Ensure all rows are in the cohort even around midnight.
    created = datetime.combine(day, datetime.min.time(), KYIV).astimezone(UTC)
    if (now - created).total_seconds() < 3600:
        day -= timedelta(days=1)
        created -= timedelta(days=1)
    paid = created + timedelta(minutes=5)
    delivered = paid + timedelta(minutes=7)
    stamp = lambda t: t.replace(tzinfo=None).isoformat(sep=" ", timespec="microseconds")  # noqa: E731
    async with crm.engine.begin() as conn:
        await conn.exec_driver_sql("CREATE TABLE little_legend_order_quotes (id INTEGER, story_id INTEGER, owner_id INTEGER, "
                                   "edition TEXT, currency TEXT, price_minor INTEGER, created_at DATETIME)")
        await conn.exec_driver_sql("CREATE TABLE little_legend_payment_receipts (quote_id INTEGER, owner_id INTEGER, "
                                   "provider TEXT, provider_reference TEXT, amount_minor INTEGER, currency TEXT, verified_at DATETIME)")
        await conn.exec_driver_sql("CREATE TABLE little_legend_fulfillment_jobs (quote_id INTEGER, owner_id INTEGER, status TEXT, "
                                   "asset_key TEXT, lease_expires_at DATETIME, lease_attempts INTEGER, delivery_started_at DATETIME, "
                                   "delivered_at DATETIME, telegram_message_id INTEGER)")
        await conn.exec_driver_sql("INSERT INTO little_legend_order_quotes VALUES (7,8,10,'digital','UAH',10000,?)", (stamp(created),))
        await conn.exec_driver_sql("INSERT INTO little_legend_payment_receipts VALUES (7,10,'wayforpay','book-private',10000,'UAH',?)", (stamp(paid),))
        await conn.exec_driver_sql("INSERT INTO little_legend_fulfillment_jobs VALUES (7,10,'ready','secret asset',NULL,3,?,?,100)", (stamp(paid), stamp(delivered)))
    gift_id = "12345678-1234-1234-1234-123456789abc"
    async with crm.factory() as session:
        session.add_all([Customer(id=1, telegram_user_id=10, name="PRIVATE USER", phone="PRIVATE PHONE", language=Language.UK,
                                  country="Ukraine", city="Kyiv", created_at=created),
                         Customer(id=2, telegram_user_id=20, name="PRIVATE OTHER", phone="PRIVATE PHONE", language=Language.UK,
                                  country="Ukraine", city="Kyiv", created_at=created)])
        await session.flush()
        session.add_all([
            Menu(id=1, customer_id=1, status="completed", is_paid=True, payment_system="wayforpay",
                 payment_id="menu-private", price_amount=120, paid_at=paid, created_at=created),
            Menu(id=2, customer_id=2, status="completed", is_paid=True, payment_system="wayforpay",
                 payment_id="second-private", price_amount=120, paid_at=paid, created_at=created),
            Menu(id=3, customer_id=2, status="failed", is_paid=False, created_at=created),
            GeneratedFile(menu_id=2, kind=FileKind.PRINT_PDF, path="PRIVATE FILE", created_at=paid),
            GeneratedFile(menu_id=2, kind=FileKind.RECIPE_SHEET, path="PRIVATE FILE", created_at=paid),
            Audit(actor="PRIVATE ACTOR", action="menu.operations.retry", details={"menu_id": 3}, created_at=paid),
            GiftPurchase(id=gift_id, request_key="x", telegram_user_id=10, product_choice="both",
                         includes_collage=True, includes_video=True, currency="UAH", collage_amount=100,
                         video_amount=100, total_amount=200, goals=[], photo_paths=[], visual_style="dark",
                         status="paid", created_at=created),
            GiftFulfillment(purchase_id=gift_id, status="delivered", collage_sent=True, video_sent=False, updated_at=delivered),
            GiftPaymentReceipt(purchase_id=gift_id, provider="wayforpay", provider_payment_id="gift-private",
                               currency="UAH", amount=200, verified_at=paid),
        ])
        for ident, product, ref, owner, amount, sent in [
            ("menu-private", "menu", "1", 10, 120, delivered),
            ("second-private", "menu", "2", 20, 120, None),
            ("gift-private", "gift_purchase", gift_id, 10, 200, None),
            ("book-private", "little_legend", "7", 10, 100, None),
        ]:
            session.add(WayForPayPayment(order_reference=ident, checkout_token=ident, product=product, reference_id=ref,
                                         telegram_user_id=owner, amount=Decimal(amount), currency="UAH", description="private",
                                         status="approved", transaction_status="Approved", test_mode=False,
                                         grants_entitlement=True, paid_at=paid, delivery_sent_at=sent))
        await session.commit()
    await record(crm.factory, "start", day)
    await record(crm.factory, "start", day)
    query = f"from_day={day}&through_day={day}"
    assert (await crm.client.get(f"{quality.PATH}?{query}")).status_code == 403
    response = await crm.client.get(f"{quality.PATH}?{query}", headers=signed(query))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["registration"] == {"new": 2, "with_order": 2, "paid": 2, "delivered": 1}
    assert data["signals"] == [{"day": day.isoformat(), "event": "start", "count": 2}]
    ready = next(r for r in data["rows"] if r["product"] == "menu" and r["delivery"] == "confirmed")
    assert ready["payment_to_delivery_seconds"] == 420
    not_sent = next(r for r in data["rows"] if r["product"] == "menu" and r["ready_evidence"] and r["delivery"] != "confirmed")
    assert not_sent["delivery"] == "no_evidence"
    gift = next(r for r in data["rows"] if r["product"] == "gift_bundle")
    assert gift["delivery"] == "uncertain" and gift["problem"] == "delivery_review"
    book = next(r for r in data["rows"] if r["product"] == "little_legend")
    assert book["delivery"] == "confirmed" and book["retries"] == 2
    failed = next(r for r in data["rows"] if r["problem"] == "production_failure")
    assert failed["retries"] == 1
    assert not any(secret in response.text for secret in ("PRIVATE", "private", "secret asset", gift_id))


@pytest.mark.asyncio
async def test_telemetry_does_not_block_handler_or_capture_identity():
    event = Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=10, type="private"),
                    from_user=User(id=10, is_bot=False, first_name="private"), text="/start@bot campaign")
    assert signal(event) == "start"
    assert signal(event.model_copy(update={"text": "/starter"})) is None
    assert signal(event.model_copy(update={"chat": Chat(id=-100, type="group")})) is None
    handler = AsyncMock(return_value="ok")
    def unavailable():
        raise RuntimeError("unavailable")
    assert await QualitySignals(unavailable)(handler, event, {}) == "ok"
    handler.assert_awaited_once()
