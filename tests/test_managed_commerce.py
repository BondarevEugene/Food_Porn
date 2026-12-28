"""Test real invoice entry point without provider network calls."""
import hmac
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from test_wayforpay import payment, settings

from app.services import bot_commerce_contract as contract
from app.services import managed_commerce as managed
from app.services.wayforpay import WayForPayService


def policy(mode, price=None):
    return {"menu_wayforpay": {"mode": mode, "price_uah": price}}


@pytest.mark.asyncio
async def test_actual_checkout_only_new_live_menu_invoice(monkeypatch):
    from app.services import wayforpay

    service = WayForPayService(settings(
        wayforpay_test_mode=False, wayforpay_merchant_account="dummy",
        wayforpay_merchant_secret_key="dummy-secret", omni_managed_commerce_enabled=True,
    ))
    repo = AsyncMock()
    repo.latest_for_product.return_value = None
    repo.create.side_effect = lambda **kw: payment(amount=kw["amount"], test_mode=kw["test_mode"])
    monkeypatch.setattr(wayforpay, "WayForPayPaymentRepository", lambda session: repo)
    session = AsyncMock()
    session.scalar.return_value = 17
    args = {"telegram_user_id": 12345, "product": "menu", "reference_id": 17, "description": "Menu"}
    monkeypatch.setattr(managed, "_cached", (policy("override", "125.50"), managed.time.monotonic()))
    attempt, _ = await service.create_checkout(session, **args, amount_override=Decimal("90"))
    assert attempt.amount == Decimal("125.50")
    assert repo.create.await_count == 1

    session.scalar.return_value = None
    with pytest.raises(wayforpay.WayForPayError, match="owner mismatch"):
        await service.create_checkout(session, **args)
    session.scalar.return_value = 17

    # A newer tariff, pause, or stale control cannot change or block an issued invoice.
    repo.latest_for_product.return_value = payment(amount=Decimal("125.50"), test_mode=False)
    for cached in ((policy("override", "150.00"), managed.time.monotonic()),
                   (policy("pause"), managed.time.monotonic()), None):
        monkeypatch.setattr(managed, "_cached", cached)
        repeated, _ = await service.create_checkout(session, **args)
        assert repeated.amount == Decimal("125.50")
    assert repo.create.await_count == 1

    repo.latest_for_product.return_value = None
    for cached in ((policy("pause"), managed.time.monotonic()), None,
                   (policy("override", "150.00"), managed.time.monotonic() - managed.TTL_SECONDS - 1)):
        monkeypatch.setattr(managed, "_cached", cached)
        with pytest.raises(managed.PolicyUnavailable):
            await service.create_checkout(session, **args)
    assert repo.create.await_count == 1

    # Explicit version zero/local policy leaves the local quote intact.
    monkeypatch.setattr(managed, "_cached", (policy("local"), managed.time.monotonic()))
    attempt, _ = await service.create_checkout(session, **args, amount_override=Decimal("90"))
    assert attempt.amount == Decimal("90.00")

    # An opted-out bot, sandbox, VIP donation and other product retain their local pricing.
    monkeypatch.setattr(managed, "_cached", (policy("pause"), managed.time.monotonic()))
    sandbox = WayForPayService(settings(omni_managed_commerce_enabled=True))
    attempt, _ = await sandbox.create_checkout(session, **args)
    assert attempt.amount == Decimal("5.00")
    attempt, _ = await service.create_checkout(session, **args, grants_entitlement=False)
    assert attempt.amount == Decimal("5.00")
    attempt, _ = await service.create_checkout(session, **{**args, "product": "wallpaper"})
    assert attempt.amount == Decimal("1.00")
    opted_out = WayForPayService(settings(wayforpay_test_mode=False, wayforpay_merchant_account="dummy",
                                         wayforpay_merchant_secret_key="dummy-secret"))
    attempt, _ = await opted_out.create_checkout(session, **args)
    assert attempt.amount == Decimal("5.00")


@pytest.mark.asyncio
async def test_signed_package_only_applies_after_accepted_receipt(monkeypatch):
    secret = "fake-local-secret"
    observed = []
    raw = contract.encode({"version": 1, "content": policy("override", "85.50")})
    allow_receipt = False
    valid_signature = True

    async def route(request):
        if request.method == "GET":
            signature = hmac.digest(secret.encode(), contract.DOMAIN + request.headers["X-Nonce"].encode()
                                    + b"\n" + raw, "sha256").hex()
            return httpx.Response(200, content=raw, headers={
                contract.SIGNATURE_HEADER: signature if valid_signature else "bad",
            })
        observed.append(request.content)
        assert request.headers["X-Signature"] == hmac.digest(
            secret.encode(), contract.RECEIPT + request.headers["X-Timestamp"].encode()
            + b"\n" + request.content, "sha256",
        ).hex()
        return httpx.Response(204 if allow_receipt else 409)

    monkeypatch.setattr(managed, "_cached", None)
    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as client:
        kwargs = {"origin": managed.ORIGIN, "key": "food_porn", "secret": secret, "telegram_id": 456}
        await managed.refresh(client, **kwargs)
        assert managed._cached is None
        allow_receipt = True
        valid_signature = False
        await managed.refresh(client, **kwargs)
        assert managed._cached is None and len(observed) == 1
        valid_signature = True
        await managed.refresh(client, **kwargs)
        assert managed._cached[0] == policy("override", "85.50")
        before = managed._cached
        await managed.refresh(client, **{**kwargs, "origin": "https://different.test"})
        assert managed._cached == before and len(observed) == 2


@pytest.mark.asyncio
async def test_persisted_quotes_and_visible_catalog(monkeypatch):
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.bot.public_prices import render_prices
    from app.database.models import AppSetting, Customer, Menu, WayForPayPayment

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    service = WayForPayService(settings(
        wayforpay_test_mode=False, wayforpay_merchant_account="dummy",
        wayforpay_merchant_secret_key="dummy-secret", omni_managed_commerce_enabled=True,
    ))
    try:
        async with engine.begin() as connection:
            for model in (Customer, Menu, WayForPayPayment, AppSetting):
                await connection.run_sync(model.__table__.create)
        async with factory() as session:
            customer = Customer(telegram_user_id=12345, name="Synthetic", phone="0", country="UA", city="Test")
            first, second = Menu(customer=customer), Menu(customer=customer)
            session.add_all([first, second])
            await session.commit()
            first_id, second_id = first.id, second.id
        args = {"telegram_user_id": 12345, "product": "menu", "description": "Menu"}
        monkeypatch.setattr(managed, "_cached", (policy("override", "125.50"), managed.time.monotonic()))
        async with factory() as session:
            old, _ = await service.create_checkout(session, **args, reference_id=first_id)
            ident = old.id
            assert old.amount == Decimal("125.50")
            assert "125.50" in await render_prices(session, "ru", settings=service.settings, telegram_id=12345)
            # Newer donation must not hide the prior entitlement-bearing invoice.
            donation, _ = await service.create_checkout(
                session, **args, reference_id=first_id, grants_entitlement=False,
            )
            assert donation.id != ident and not donation.grants_entitlement
        monkeypatch.setattr(managed, "_cached", (policy("override", "150.00"), managed.time.monotonic()))
        async with factory() as session:
            old, _ = await service.create_checkout(session, **args, reference_id=first_id)
            assert old.id == ident and old.amount == Decimal("125.50")
            new, _ = await service.create_checkout(session, **args, reference_id=second_id)
            assert new.amount == Decimal("150.00")
            assert await session.scalar(select(func.count()).select_from(WayForPayPayment)) == 3
        monkeypatch.setattr(managed, "_cached", None)
        async with factory() as session:
            old, _ = await service.create_checkout(session, **args, reference_id=first_id)
            assert old.id == ident and old.amount == Decimal("125.50")
            assert "новые счета недоступны" in await render_prices(
                session, "ru", settings=service.settings, telegram_id=12345,
            )
    finally:
        await engine.dispose()
