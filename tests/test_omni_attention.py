"""Read-only operational counters, never order or contact details."""
import hashlib
import hmac
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.crm import omni_attention as report
from app.database.models import Customer, Language, Menu, MenuStatus, WayForPayPayment
from test_mini_crm import crm, signed  # noqa: F401

KEY = "ab" * 32


def headers(age=0, domain=report.DOMAIN):
    stamp = str(int(time.time()) - age)
    body = f"{domain}.{stamp}.GET.{report.PATH}".encode()
    return {"X-Omni-Timestamp": stamp, "X-Omni-Signature": hmac.new(KEY.encode(), body, hashlib.sha256).hexdigest()}


def configure(fixture, monkeypatch):
    settings = SimpleNamespace(omni_fleet_ingest_secret=SecretStr(KEY), omni_fleet_bot_key="food_porn",
                               omni_fleet_crm_url="https://omnifactory.up.railway.app")
    monkeypatch.setattr(report, "get_settings", lambda: settings)
    monkeypatch.setattr(report, "async_session_maker", fixture.factory)
    return settings


@pytest.mark.asyncio
async def test_attention_endpoint_rejects_missing_stale_and_wrong_purpose(crm, monkeypatch):  # noqa: F811
    config = configure(crm, monkeypatch)
    assert (await crm.client.get(report.PATH)).status_code == 403
    assert (await crm.client.get(report.PATH, headers=headers(age=61))).status_code == 403
    assert (await crm.client.get(report.PATH, headers=headers(domain="fleet-read"))).status_code == 403
    assert (await crm.client.get(report.PATH + "?ignored=1", headers=headers())).status_code == 403
    assert (await crm.client.post(report.PATH, headers=headers())).status_code == 405
    assert (await crm.client.get(report.PATH, headers=headers())).status_code == 503  # missing ledger is not zero
    config.omni_fleet_crm_url = "https://unrelated.invalid"
    assert (await crm.client.get(report.PATH, headers=headers())).status_code == 404


@pytest.mark.asyncio
async def test_counts_never_disclose_customers_and_ignore_test_or_already_sent(crm, monkeypatch):  # noqa: F811
    configure(crm, monkeypatch)
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "a" * 40)
    monkeypatch.setenv("RAILWAY_DEPLOYMENT_ID", "12345678-abcd-abcd-abcd-123456789abc")
    now = datetime.now(UTC)
    old = now - timedelta(minutes=20)
    async with crm.engine.begin() as conn:
        await conn.exec_driver_sql(
            "CREATE TABLE little_legend_production_effects "
            "(story_id INTEGER, kind TEXT, status TEXT, updated_at DATETIME)"
        )
        await conn.exec_driver_sql(
            "INSERT INTO little_legend_production_effects VALUES "
            "(1,'telegram_pdf','uncertain',?), (1,'telegram_pdf','uncertain',?), "
            "(2,'telegram_pdf','confirmed',?), (3,'telegram_pdf','dispatched',?)",
            (old, old, old, now),
        )
    async with crm.factory() as db:
        db.add(Customer(id=1, telegram_user_id=777, name="Private Person", phone="+380000", country="test", city="test", language=Language.UK))
        await db.flush()
        for idx, reference, test_mode, sent in (
            (1, "private-ref", False, None), (2, "test-ref", True, None), (3, "sent-ref", False, now),
            (4, "old-ref", False, None),
        ):
            db.add(Menu(id=idx, customer_id=1, status=MenuStatus.FAILED.value if idx == 1 else "paid",
                        is_paid=True, payment_system="wayforpay",
                        payment_id=reference if idx != 4 else "replaced-ref", error_message="private error text",
                        created_at=old, updated_at=old))
            db.add(WayForPayPayment(telegram_user_id=777, product="menu", reference_id=str(idx),
                                    order_reference=reference, checkout_token=reference, amount=Decimal(200),
                                    currency="UAH", description="private payment memo", status="approved",
                                    test_mode=test_mode, paid_at=old, delivery_due_at=old, delivery_sent_at=sent))
        db.add(Menu(id=10, customer_id=1, status=MenuStatus.COMPLETED.value, created_at=now - timedelta(days=1)))
        db.add(Menu(id=11, customer_id=1, status=MenuStatus.COMPLETED.value, created_at=now - timedelta(days=8)))
        await db.commit()
    out = await crm.client.get(report.PATH, headers=headers())
    assert out.status_code == 200, out.text
    assert out.headers["cache-control"] == "private, no-store"
    assert out.json()["counts"] == {
        "wayforpay_overdue": 1, "menu_failed_7d": 1, "gift_delivery_error": 0, "book_delivery_review": 1,
    }
    assert out.json()["passport"] == {
        "menus_7d": {"created": 5, "ready": 1},
        "build": {"git_sha": "a" * 40, "deployment_id": "12345678-abcd-abcd-abcd-123456789abc"},
    }
    monkeypatch.setenv("RAILWAY_DEPLOYMENT_ID", "not-a-deployment-private-value")
    next_report = await crm.client.get(report.PATH, headers=headers())
    assert next_report.json()["passport"]["build"]["deployment_id"] is None
    assert "not-a-deployment-private-value" not in next_report.text
    for private in ("Private Person", "private error text", "private-ref", "private payment memo"):
        assert private not in out.text


    for path, count_key in (
        ("payments", "wayforpay_overdue"), ("menu", "menu_failed_7d"),
    ):
        url = "/crm/api/order-recovery?queue=" + path
        assert (await crm.client.get(url)).status_code == 401
        assert (await crm.client.get(url, headers=signed(12, "vipperson"))).status_code == 403
        result = await crm.client.get(url, headers=signed())
        assert result.status_code == 200, result.text
        assert result.headers["cache-control"] == "private, no-store"
        data = result.json()
        assert data["total"] == out.json()["counts"][count_key]
        assert [(row["id"], row["product"]) for row in data["items"]] == [("1", "menu")]
        assert set(data["items"][0]) == {"id", "product", "since"}
        for private in ("Private Person", "private error text", "private-ref", "private payment memo"):
            assert private not in result.text
        next_page = await crm.client.get(url + "&page=2", headers=signed())
        assert next_page.json()["items"] == []
    assert (await crm.client.get("/crm/api/order-recovery?queue=all", headers=signed())).status_code == 422


@pytest.mark.asyncio
async def test_recovery_ticket_carries_only_whitelisted_view(crm):  # noqa: F811
    from app.crm.login_tickets import issue_crm_login_url

    url = await issue_crm_login_url(crm.factory, 42)
    path = "/crm/entry/" + url.rsplit("/", 1)[-1]
    view = path + "?view=payments"
    assert (await crm.client.get(view)).status_code == 200
    invalid = await crm.client.post(path + "?view=https://example.org", follow_redirects=False)
    assert invalid.status_code == 422
    entry = await crm.client.post(view, follow_redirects=False)
    assert entry.status_code == 303 and entry.headers["location"] == "/crm#recovery-payments"
    assert (await crm.client.get("/crm/api/order-recovery?queue=payments")).status_code == 200
