"""Contract for owner-paired aggregate management reporting."""

import hmac
import time
from datetime import UTC, datetime, timedelta

import pytest
from test_omni_attention import KEY, configure

from app.crm import omni_attention, omni_management
from app.database.models import Customer, Language, Menu, MenuStatus
from test_mini_crm import crm  # noqa: F401

TARGET = omni_management.PATH + "/7"


def sign(target=TARGET, domain=omni_management.DOMAIN, delay=0):
    stamp = str(int(time.time()) - delay)
    return {
        "X-Omni-Timestamp": stamp,
        "X-Omni-Signature": hmac.digest(KEY.encode(), f"{domain}.{stamp}.GET.{target}".encode(), "sha256").hex(),
    }


@pytest.mark.asyncio
async def test_signatures_are_limited_to_exact_route_and_window(crm, monkeypatch):  # noqa: F811
    configure(crm, monkeypatch)
    monkeypatch.setattr(omni_management, "async_session_maker", crm.factory)
    assert (await crm.client.get(TARGET)).status_code == 403
    assert (await crm.client.get(TARGET, headers=sign(delay=61))).status_code == 403
    assert (await crm.client.get(TARGET, headers=sign(domain=omni_attention.DOMAIN))).status_code == 403
    assert (await crm.client.get(TARGET.replace("/7", "/30"), headers=sign())).status_code == 403
    assert (await crm.client.get(TARGET + "?a=1", headers=sign())).status_code == 403
    assert (await crm.client.get(TARGET.replace("/7", "/10"), headers=sign())).status_code == 404
    assert (await crm.client.get(TARGET, headers=sign())).status_code == 503


@pytest.mark.asyncio
async def test_cohorts_use_separate_windows_and_no_synthetic_payment_date(crm, monkeypatch):  # noqa: F811
    configure(crm, monkeypatch)
    monkeypatch.setattr(omni_management, "async_session_maker", crm.factory)
    async with crm.engine.begin() as conn:
        await conn.exec_driver_sql(
            "CREATE TABLE little_legend_production_effects "
            "(story_id INTEGER, kind TEXT, status TEXT, updated_at DATETIME)"
        )
    now = datetime.now(UTC)
    async with crm.factory() as session:
        session.add(Customer(id=1, telegram_user_id=9123456, name="Secret Client",
                             phone="+380000", country="test", city="test", language=Language.UK))
        await session.flush()
        for idx, ago, status, provider, payment_age in (
            (1, 3, MenuStatus.COMPLETED, "wayforpay", 2),
            (2, 4, MenuStatus.FAILED, None, None),
            (3, 1, MenuStatus.COMPLETED, "vip", 1),
            (4, 10, MenuStatus.COMPLETED, "telegram_stars", 1),
            (5, 12, MenuStatus.COMPLETED, "telegram_stars", 11),
            (6, 1, MenuStatus.DRAFT, None, None),
            (7, 3, MenuStatus.COMPLETED, "unknown", 2),
            (8, 2, MenuStatus.COMPLETED, "wayforpay", None),
            (9, 120, MenuStatus.WAITING_FOR_PAYMENT, None, None),
        ):
            session.add(Menu(id=idx, customer_id=1, status=status, created_at=now - timedelta(days=ago),
                             updated_at=now - timedelta(days=ago), is_paid=provider is not None,
                             price_amount=987654, error_message="Secret Error", payment_system=provider,
                             paid_at=now - timedelta(days=payment_age) if payment_age is not None else None))
        await session.commit()
    response = await crm.client.get(TARGET, headers=sign())
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    assert data["current"]["menu"] == {
        "created": 6, "draft": 1, "commercial": 3, "converted": 1, "vip": 1,
        "unclassified": 1, "paid_cash": 1, "paid_stars": 1,
    }
    assert data["previous"]["menu"]["converted"] == 1
    assert data["previous"]["menu"]["commercial"] == 2
    assert data["previous"]["menu"]["paid_stars"] == 1
    assert data["backlog"] == {"wait_payment": 1, "production": 0, "print": 0, "failed": 1}
    assert data["incidents"]["menu_failed_7d"] == 1
    for private in ("Secret Client", "Secret Error", "987654", "9123456", "+380000"):
        assert private not in response.text
