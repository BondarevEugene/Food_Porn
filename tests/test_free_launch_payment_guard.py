"""Public free launch blocks new payment initiation, including old inline actions."""
from unittest.mock import AsyncMock

import pytest

from app.config import Settings
from app.services import stars
from app.services.payment import PaymentError, PaymentService
from app.services.wayforpay import WayForPayError, WayForPayService


@pytest.mark.asyncio
async def test_public_launch_prevents_stars_invoice_and_precheckout(monkeypatch):
    settings = Settings(_env_file=None, public_free_generation_enabled=True)
    monkeypatch.setattr(stars, "get_settings", lambda: settings)
    bot = AsyncMock()
    ref = stars.OrderRef("wallpaper", 1, 42, 10)
    with pytest.raises(ValueError, match="paused"):
        await stars.create_invoice(bot, ref)
    bot.create_invoice_link.assert_not_awaited()
    assert not await stars.payment_is_available(None, ref)


@pytest.mark.asyncio
async def test_public_launch_blocks_card_providers_before_any_network_or_credentials():
    settings = Settings(_env_file=None, public_free_generation_enabled=True, wayforpay_test_mode=True)
    with pytest.raises(WayForPayError, match="paused"):
        await WayForPayService(settings).create_checkout(None, telegram_user_id=42, product="menu",
                                                        reference_id=1, description="synthetic")
    with pytest.raises(PaymentError, match="paused"):
        await PaymentService(settings).create_portmone_invoice(1, 10, "synthetic")
    with pytest.raises(PaymentError, match="paused"):
        await PaymentService(settings).create_mono_invoice(1, 10, "synthetic")
