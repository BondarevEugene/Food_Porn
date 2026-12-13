from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import wayforpay as api
from app.config import Settings
from app.database.models import (
    Customer,
    FileKind,
    GeneratedFile,
    Menu,
    MenuItem,
    WallpaperOrder,
    WayForPayPayment,
)
from app.services.wayforpay import _signature
from app.services.wayforpay_delivery import WayForPayDeliveryWorker


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("product", "sandbox", "existing_payment", "send_failure"),
    [
        ("menu", False, False, False),
        ("menu", False, False, True),
        ("wallpaper", False, False, False),
        ("menu", True, False, False),
        ("menu", False, True, False),
    ],
)
async def test_signed_callback_delivers_without_telegram_button(
    tmp_path, monkeypatch, product, sandbox, existing_payment, send_failure
):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        public_base_url="https://example.com",
        wayforpay_merchant_account="fake-merchant",
        wayforpay_merchant_secret_key="fake-local-secret",
        wayforpay_test_mode=sandbox,
    )
    monkeypatch.setattr(api, "async_session_maker", factory)
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(api.router)
    bot = SimpleNamespace(send_media_group=AsyncMock())
    if send_failure:
        bot.send_media_group.side_effect = [TimeoutError(), None]
    worker = WayForPayDeliveryWorker(factory, bot, settings)
    docs = [tmp_path / name for name in ("first.pdf", "second.pdf")]
    for doc in docs:
        doc.write_bytes(b"test")
    monkeypatch.setattr(
        "app.services.wayforpay_delivery.create_print_bundle", lambda *a, **kw: docs[0]
    )

    try:
        async with engine.begin() as conn:
            for model in (Customer, Menu, MenuItem, GeneratedFile, WallpaperOrder, WayForPayPayment):
                await conn.run_sync(model.__table__.create)
        async with factory() as session:
            if product == "menu":
                order = Menu(
                    customer=Customer(
                        telegram_user_id=12345, name="Test", phone="0", country="UA", city="Test"
                    ),
                    is_paid=existing_payment,
                    payment_system="telegram_stars" if existing_payment else None,
                    files=[
                        GeneratedFile(kind=FileKind.PRINT_PDF, path=str(docs[0])),
                        GeneratedFile(kind=FileKind.RECIPE_SHEET, path=str(docs[1])),
                    ],
                )
            else:
                order = WallpaperOrder(
                    telegram_user_id=12345, amount=Decimal("5.00"),
                    mobile_path=str(docs[0]), desktop_path=str(docs[1]),
                )
            session.add(order)
            await session.flush()
            payment = WayForPayPayment(
                telegram_user_id=12345, product=product, reference_id=str(order.id),
                order_reference="test-order", checkout_token="fake-token",
                amount=Decimal("5.00"), description="test",
                test_mode=sandbox, grants_entitlement=not sandbox,
            )
            session.add(payment)
            await session.commit()
            payment_id = payment.id

        pending = {
            "merchantAccount": "fake-merchant", "orderReference": "test-order",
            "amount": "5.00", "currency": "UAH", "authCode": "a",
            "cardPan": "", "transactionStatus": "Approved", "reasonCode": "1100",
        }
        approved = {**pending, "merchantSignature": _signature(
            "fake-local-secret", list(pending.values())
        )}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            refused = await client.post("/payments/wayforpay/webhook", json=pending)
            assert refused.status_code == 400
            assert not await worker.deliver_next()
            response = await client.post("/payments/wayforpay/webhook", json=approved)
            assert response.status_code == 200

            if sandbox or existing_payment:
                assert not await worker.deliver_next()
                bot.send_media_group.assert_not_awaited()
                return

            assert await worker.deliver_next()
            if send_failure:
                assert not await worker.deliver_next()
                async with factory() as session:
                    record = await session.get(WayForPayPayment, payment_id)
                    assert record.status == "approved"
                    assert record.delivery_sent_at is None
                    record.delivery_due_at = datetime.now(UTC) - timedelta(seconds=1)
                    await session.commit()
                # New worker instance: retry is persisted, not in an in-memory task.
                worker = WayForPayDeliveryWorker(factory, bot, settings)
                assert await worker.deliver_next()

            async with factory() as session:
                record = await session.get(WayForPayPayment, payment_id)
                assert record.delivery_sent_at is not None
                assert record.delivery_due_at is None
            assert (await client.post("/payments/wayforpay/webhook", json=approved)).status_code == 200
            assert not await worker.deliver_next()
            assert bot.send_media_group.await_count == (2 if send_failure else 1)
            assert bot.send_media_group.await_args.kwargs["chat_id"] == 12345
            assert len(bot.send_media_group.await_args.kwargs["media"]) == (
                2 if product == "menu" else 3
            )
    finally:
        await engine.dispose()
