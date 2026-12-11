import hashlib
import hmac
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import MetaData, func, insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import wayforpay as transport
from app.config import Settings
from app.database.models import WayForPayPayment
from app.little_legend.fulfillment_queue import fulfillment_jobs
from app.little_legend.order_quotes import order_quotes
from app.little_legend.payment_entitlement import receipts
from app.little_legend.payment_reconciliation import inspect_book_payments
from app.little_legend.refund_journal import refund_entries
from app.little_legend.router import stories
from app.services.wayforpay import (
    TEST_MERCHANT_ACCOUNT,
    TEST_MERCHANT_SECRET,
    WayForPayError,
    WayForPayService,
    apply_verified_payment,
    wayforpay_entitlement_is_active,
)


@pytest.fixture
async def factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'pay.db'}")
    meta = MetaData()
    for table in (stories, order_quotes, receipts, fulfillment_jobs, WayForPayPayment.__table__, refund_entries):
        table.to_metadata(meta)
    async with engine.begin() as conn:
        await conn.run_sync(meta.create_all)
        await conn.execute(insert(stories).values(
            id=2, owner_id=9, title="Fixture", hero="Fixture", data="{}", updated_at=datetime.now(UTC),
        ))
        await conn.execute(insert(order_quotes).values(
            id=12, story_id=2, owner_id=9, edition="digital", currency="UAH",
            price_minor=12900, status="quoted", created_at=datetime.now(UTC),
        ))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def attempt(name, *, local="pending", provider=None, test=False):
    return WayForPayPayment(
        telegram_user_id=9, product="little_legend", reference_id="12",
        order_reference=f"internal-provider-ref-{name}", checkout_token=f"private-token-{name}",
        amount=Decimal("129"), currency="UAH", description="Local fixture",
        status=local, transaction_status=provider, test_mode=test, grants_entitlement=True,
    )


@pytest.mark.asyncio
async def test_holds_stay_pending_and_reuse_earlier_attempt(factory, monkeypatch):
    service = WayForPayService(Settings(
        _env_file=None, public_base_url="https://example.org", little_legend_live_checkout_enabled=True,
    ))
    monkeypatch.setattr(service, "credentials", lambda: None)
    monkeypatch.setattr(service, "checkout_url", lambda saved: f"/local/{saved.id}")
    async with factory() as session:
        first, later = attempt("first"), attempt("later")
        session.add_all([first, later])
        await session.commit()
        for value in ("Pending", "InProcessing", "WaitingAuthComplete"):
            assert not await apply_verified_payment(session, first, {"transactionStatus": value})
            assert first.status == "pending"
        reused, _ = await service.create_checkout(
            session, telegram_user_id=9, product="little_legend", reference_id=12,
            description="Local fixture", amount_override=Decimal("129"),
        )
        assert reused.id == first.id
        assert await session.scalar(select(func.count(WayForPayPayment.id))) == 2
        assert not await session.scalar(select(func.count(fulfillment_jobs.c.quote_id)))


@pytest.mark.asyncio
async def test_verified_receipt_belongs_to_exact_attempt_and_duplicate_is_flagged(factory):
    async with factory() as session:
        first, duplicate, sandbox = attempt("first"), attempt("duplicate"), attempt("sandbox", test=True)
        session.add_all([first, duplicate, sandbox])
        await session.commit()
        payload = {"transactionStatus": "Approved"}
        assert not await apply_verified_payment(session, sandbox, payload)
        assert not await wayforpay_entitlement_is_active(session, sandbox)
        assert await session.scalar(select(func.count(receipts.c.quote_id))) == 0
        assert await apply_verified_payment(session, first, payload)
        assert await apply_verified_payment(session, first, payload)
        assert not await apply_verified_payment(session, first, {"transactionStatus": "Pending"})
        assert first.transaction_status == "Approved"
        assert not await apply_verified_payment(session, duplicate, payload)
        assert await wayforpay_entitlement_is_active(session, first)
        assert not await wayforpay_entitlement_is_active(session, duplicate)
        assert await session.scalar(select(func.count(receipts.c.quote_id))) == 1
        assert await session.scalar(select(func.count(fulfillment_jobs.c.quote_id))) == 1
        report = await inspect_book_payments(session, 12)
        assert report["receipt_state"] == "verified"
        assert {a["state"] for a in report["attempts"]} == {"verified", "duplicate_charge_review", "sandbox"}
        assert "private-token" not in repr(report) and "internal-provider-ref" not in repr(report)


@pytest.mark.asyncio
async def test_pilot_refuses_live_book_checkout(factory, monkeypatch):
    svc = WayForPayService(Settings(_env_file=None, app_env="pilot", wayforpay_test_mode=False))
    monkeypatch.setattr(svc, "credentials", lambda: None)
    async with factory() as session:
        with pytest.raises(WayForPayError, match="disabled in pilot"):
            await svc.create_checkout(
                session, telegram_user_id=9, product="little_legend", reference_id=12,
                description="Local fixture", amount_override=Decimal("129"),
            )
        assert await session.scalar(select(func.count(WayForPayPayment.id))) == 0


@pytest.mark.asyncio
async def test_hosted_bridge_does_not_present_second_payment_while_processing(factory, monkeypatch):
    async with factory() as session:
        session.add(attempt("pending", provider="InProcessing"))
        await session.commit()
    monkeypatch.setattr(transport, "async_session_maker", factory)
    app = FastAPI()
    app.include_router(transport.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/payments/wayforpay/checkout/private-token-pending")
    assert response.status_code == 200
    assert "Не сплачуйте повторно" in response.text
    assert "secure.wayforpay.com" not in response.text
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_refund_journal_partial_full_duplicate_and_attempt_isolation(factory):
    from app.little_legend.refund_journal import RefundJournalError, append_refund_observation

    async with factory() as session:
        first = attempt("first", local="approved")
        duplicate = attempt("duplicate", local="approved")
        sandbox = attempt("sandbox", local="approved", test=True)
        session.add_all([first, duplicate, sandbox])
        await session.commit()
        base = {"quote_id": 12, "actor": "test:owner"}
        assert await append_refund_observation(
            session, **base, payment_id=first.id, cumulative_minor=5000, expected_previous_minor=0,
        )
        assert not await append_refund_observation(
            session, **base, payment_id=first.id, cumulative_minor=5000, expected_previous_minor=0,
        )
        with pytest.raises(RefundJournalError):
            await append_refund_observation(
                session, **base, payment_id=first.id, cumulative_minor=12900, expected_previous_minor=0,
            )
        with pytest.raises(RefundJournalError):
            await append_refund_observation(
                session, **base, payment_id=first.id, cumulative_minor=12901, expected_previous_minor=5000,
            )
        with pytest.raises(RefundJournalError):
            await append_refund_observation(
                session, **base, payment_id=sandbox.id, cumulative_minor=4000, expected_previous_minor=0,
            )
        assert await append_refund_observation(
            session, **base, payment_id=first.id, cumulative_minor=12900, expected_previous_minor=5000,
        )
        assert await append_refund_observation(
            session, **base, payment_id=duplicate.id, cumulative_minor=2000, expected_previous_minor=0,
        )
        await session.commit()
        report = await inspect_book_payments(session, 12)
        by_id = {a["id"]: a for a in report["attempts"]}
        assert by_id[first.id]["refunded_minor"] == 12900
        assert by_id[duplicate.id]["refunded_minor"] == 2000
        assert by_id[sandbox.id]["refundable_minor"] == 0
        assert sorted(a["increment_minor"] for a in report["refund_history"]) == [2000, 5000, 7900]
        assert "test:owner" not in repr(report)
        assert not await session.scalar(select(func.count(receipts.c.quote_id)))


def signed_book_event(name, *, account, secret, status="Approved"):
    payload = {
        "merchantAccount": account,
        "orderReference": f"internal-provider-ref-{name}",
        "amount": "129.00",
        "currency": "UAH",
        "authCode": "LOCAL_FIXTURE",
        "cardPan": "411111******1111",
        "transactionStatus": status,
        "reasonCode": "1100",
    }
    payload["merchantSignature"] = hmac.new(
        secret.encode(), ";".join(payload.values()).encode(), hashlib.md5,
    ).hexdigest()
    return payload


@pytest.mark.asyncio
@pytest.mark.parametrize("environment,test_mode", [
    ("pilot", False), ("pilot", True), ("production", True), ("production", False),
])
async def test_book_payment_http_mode_and_receipt(factory, monkeypatch, environment, test_mode):
    account = TEST_MERCHANT_ACCOUNT if test_mode else "local_fixture_merchant"
    secret = TEST_MERCHANT_SECRET if test_mode else "local-fixture-only"
    settings = Settings(
        _env_file=None, app_env=environment, wayforpay_test_mode=test_mode,
        public_base_url="https://example.org", little_legend_live_checkout_enabled=True,
        wayforpay_merchant_account=account, wayforpay_merchant_secret_key=secret,
    )
    monkeypatch.setattr(transport, "get_settings", lambda: settings)
    monkeypatch.setattr(transport, "async_session_maker", factory)
    app = FastAPI()
    app.include_router(transport.router)
    async with factory.begin() as session:
        primary, duplicate = attempt("primary"), attempt("duplicate")
        sandbox, sandbox_no_grant = attempt("sandbox", test=True), attempt("sandbox-no-grant", test=True)
        sandbox_no_grant.grants_entitlement = False
        session.add_all([primary, duplicate, sandbox, sandbox_no_grant])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async def callback(name, **changes):
            payload = signed_book_event(name, account=account, secret=secret)
            payload.update(changes)
            return await client.post("/payments/wayforpay/webhook", json=payload)

        async def checkout(name):
            return await client.get(f"/payments/wayforpay/checkout/private-token-{name}")

        allow_live = environment != "pilot" and not test_mode
        assert (await callback("primary", merchantSignature="invalid")).status_code == (400 if allow_live else 409)
        cases = [
            ("primary", allow_live), ("duplicate", allow_live),
            ("sandbox", test_mode), ("sandbox-no-grant", test_mode),
        ]
        for name, permitted in cases:
            assert (await checkout(name)).status_code == (200 if permitted else 409)
        for name, permitted in cases:
            if name == "duplicate" and allow_live:
                assert (await checkout(name)).status_code == 409
            for _ in range(2):
                response = await callback(name)
                assert response.status_code == (200 if permitted else 409)
                if permitted:
                    assert response.json()["status"] == "accept"

        if allow_live:
            assert "Оплату вже підтверджено" in (await checkout("primary")).text
            reviewed = await checkout("duplicate")
            assert "Не сплачуйте повторно" in reviewed.text
            assert reviewed.headers["cache-control"] == "no-store"
        if test_mode:
            sample = await checkout("sandbox")
            assert "створення книги не запущено" in sample.text
            assert sample.headers["referrer-policy"] == "no-referrer"

    async with factory() as session:
        assert await session.scalar(select(func.count(receipts.c.quote_id))) == int(allow_live)
        assert await session.scalar(select(func.count(fulfillment_jobs.c.quote_id))) == int(allow_live)
        assert await session.scalar(select(func.count(refund_entries.c.payment_id))) == 0
        stored = await session.get(WayForPayPayment, sandbox_no_grant.id)
        if test_mode:
            assert stored.error_message == "sandbox_only_no_entitlement"
        else:
            assert stored.status == "pending"
