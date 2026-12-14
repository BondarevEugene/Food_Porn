from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.public_prices import render_prices
from app.config import Settings
from app.crm.models import CRMBase
from app.database.models import AppSetting
from app.services.gift_purchases import COLLAGE_PRICE_KEY, VIDEO_PRICE_KEY, create_gift_quote
from app.services.settings_service import set_setting


@pytest.mark.asyncio
async def test_customer_prices_match_new_quotes_and_ignore_checkout_mode(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(AppSetting.__table__.create)
        await conn.run_sync(CRMBase.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    cfg = Settings(
        _env_file=None, gift_unified_checkout_enabled=True,
        public_base_url="https://example.org", wayforpay_merchant_account="merchant",
        wayforpay_merchant_secret_key="example-secret", wayforpay_merchant_domain="example.org",
    )
    async with factory() as session:
        await set_setting(session, COLLAGE_PRICE_KEY, "150")
        await set_setting(session, VIDEO_PRICE_KEY, "200.10")
        first = await render_prices(session, "ru", settings=cfg, telegram_id=1)
        assert "<b>Коллаж + видео</b>\n— ⭐ · 350.10 грн · — USD" in first
        sandbox = cfg.model_copy(update={"wayforpay_test_mode": True})
        preview = await render_prices(session, "ru", settings=sandbox, telegram_id=1)
        assert preview == first
        english = await render_prices(session, "en", settings=sandbox, telegram_id=1)
        assert "<b>Collage + video</b>\n— ⭐ · 350.10 UAH · — USD" in english
        await set_setting(session, "product_availability_video", "off")
        hidden = await render_prices(session, "ru", settings=cfg, telegram_id=1)
        assert "Видеоистория" not in hidden
    photo = tmp_path / "sample.jpg"
    photo.write_bytes(b"fixture only")
    payload = dict(
        settings=cfg, user_id=42, choice="both", goals=["example"] * 5,
        photo_paths=[photo], style="light",
    )
    old = await create_gift_quote(factory, **payload)
    assert old.total_amount == Decimal("350.10")
    async with factory() as session:
        await set_setting(session, VIDEO_PRICE_KEY, "250.20")
    new = await create_gift_quote(factory, **payload)
    assert new.id != old.id and old.total_amount == Decimal("350.10")
    assert new.total_amount == Decimal("400.20")
    await engine.dispose()


@pytest.mark.asyncio
async def test_menu_tariff_change_does_not_replace_existing_wayforpay_invoice():
    from app.database.models import WayForPayPayment
    from app.services.wayforpay import WayForPayService

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(WayForPayPayment.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    cfg = Settings(
        _env_file=None, public_base_url="https://example.org", wayforpay_merchant_account="merchant",
        wayforpay_merchant_secret_key="example-secret", wayforpay_merchant_domain="example.org",
    )
    payments = WayForPayService(cfg)
    async with factory() as session:
        old, old_link = await payments.create_checkout(
            session, telegram_user_id=42, product="menu", reference_id=1,
            description="Menu", amount_override=Decimal("125"),
        )
        saved, saved_link = await payments.create_checkout(
            session, telegram_user_id=42, product="menu", reference_id=1,
            description="Menu", amount_override=Decimal("275"),
        )
        fresh, _ = await payments.create_checkout(
            session, telegram_user_id=42, product="menu", reference_id=2,
            description="Menu", amount_override=Decimal("275"),
        )
        assert saved_link == old_link and saved.id == old.id and saved.amount == Decimal("125")
        assert fresh.amount == Decimal("275")
    await engine.dispose()
