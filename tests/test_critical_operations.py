"""Alert only on sustained database failure and terminal provider outcomes."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import APITimeoutError, BadRequestError, RateLimitError

from app.bot.handlers.critical_alerts import alert_test_command
from app.services.critical_operations import (
    AIResultUnavailable,
    DatabaseWatchdog,
    ai_failure_reason,
    bind_critical_notifier,
    critical_recipient,
    needs_active_database_probe,
    report_terminal_ai,
)
from app.services.factory_alerts import FactoryAlertNotifier


def test_recipient_is_single_allowed_admin_and_probe_local_only():
    assert critical_recipient(SimpleNamespace(admin_telegram_ids=(42, 42))) == (42,)
    assert critical_recipient(SimpleNamespace(admin_telegram_ids=(42, 43))) == ()
    assert critical_recipient(SimpleNamespace(admin_telegram_ids=(42, 43), critical_alert_telegram_id=43)) == (43,)
    assert critical_recipient(SimpleNamespace(admin_telegram_ids=(42,), critical_alert_telegram_id=43)) == ()
    assert needs_active_database_probe("postgresql+asyncpg://database.railway.internal:5432/test")
    assert not needs_active_database_probe("postgresql+asyncpg://example.neon.tech/test")
    assert not needs_active_database_probe("postgresql+asyncpg://database.railway.internal.example/test")


@pytest.mark.asyncio
async def test_three_failed_checks_are_not_enough_before_sixty_seconds():
    send = AsyncMock()
    unavailable = True
    now = 0

    async def probe():
        if unavailable:
            raise OSError("SECRET: Your account or project has exceeded the quota")

    monitor = DatabaseWatchdog(probe, FactoryAlertNotifier(send, (42,)), clock=lambda: now)
    for tick in (0, 20, 40, 59):
        now = tick
        await monitor.sample()
    send.assert_not_awaited()
    now = 60
    await monitor.sample()
    now = 90
    await monitor.sample()
    assert send.await_count == 1
    assert send.await_args.args[0] == 42 and "исчерпан лимит" in send.await_args.args[1]
    assert "SECRET" not in send.await_args.args[1]
    unavailable = False
    await monitor.sample()
    assert send.await_count == 1
    await monitor.sample()
    await monitor.sample()
    assert send.await_count == 2
    assert "снова отвечает" in send.await_args.args[1]


@pytest.mark.asyncio
async def test_transient_database_fault_is_silent_and_failed_alert_can_retry():
    now = 0
    send = AsyncMock(side_effect=[RuntimeError("secret"), None])
    check = AsyncMock(side_effect=OSError("temporary"))
    monitor = DatabaseWatchdog(check, FactoryAlertNotifier(send, (42,)), clock=lambda: now)
    await monitor.sample()
    now = 20
    check.side_effect = None
    await monitor.sample()
    send.assert_not_awaited()
    check.side_effect = TimeoutError()
    for tick in (40, 60, 80, 100, 120):
        now = tick
        await monitor.sample()
    assert send.await_count == 2  # first send failed, so the later check retried it


@pytest.mark.asyncio
async def test_terminal_ai_timeout_quota_empty_but_not_moderation():
    req = httpx.Request("POST", "https://api.openai.com/v1/images/edits")
    limited = RateLimitError(
        "Sensitive provider body should not be copied",
        response=httpx.Response(429, request=req),
        body={"code": "insufficient_quota"},
    )
    moderation = BadRequestError(
        "Sensitive customer input",
        response=httpx.Response(400, request=req),
        body={"code": "moderation_blocked"},
    )
    timeout = APITimeoutError(req)
    assert ai_failure_reason(timeout) == "timeout"
    assert ai_failure_reason(limited) == "quota"
    assert ai_failure_reason(moderation) is None
    assert ai_failure_reason(AIResultUnavailable("private data")) == "empty"
    assert ai_failure_reason(ValueError("bad image format")) is None
    send = AsyncMock()
    with bind_critical_notifier(FactoryAlertNotifier(send, (42,))):
        await report_terminal_ai("gift", ai_failure_reason(moderation))
        send.assert_not_awaited()
        await report_terminal_ai("gift", ai_failure_reason(limited))
        await report_terminal_ai("menu", ai_failure_reason(limited))
        await report_terminal_ai("menu", ai_failure_reason(timeout))
        await report_terminal_ai("menu", ai_failure_reason(timeout))
    assert send.await_count == 2
    assert all("Sensitive" not in call.args[1] for call in send.await_args_list)
    assert "не ответил" in send.await_args.args[1]


@pytest.mark.asyncio
async def test_watchdog_lifecycle():
    called = asyncio.Event()

    async def check():
        called.set()

    monitor = DatabaseWatchdog(check, FactoryAlertNotifier(AsyncMock(), (42,)))
    monitor.start()
    await asyncio.wait_for(called.wait(), .5)
    await monitor.stop()
    assert monitor._task is None



@pytest.mark.asyncio
async def test_test_command_accepts_only_owner_and_private_chat():
    settings = SimpleNamespace(admin_telegram_ids=(42,))
    message = SimpleNamespace(chat=SimpleNamespace(id=42), from_user=SimpleNamespace(id=43), answer=AsyncMock())
    send = AsyncMock()
    with bind_critical_notifier(FactoryAlertNotifier(send, (42,))):
        await alert_test_command(message, settings)
        send.assert_not_awaited()
        message.from_user.id = 42
        await alert_test_command(message, settings)
    send.assert_awaited_once()
    assert "Аварии нет" in send.await_args.args[1]
