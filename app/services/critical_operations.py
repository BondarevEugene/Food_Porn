"""Small, read-only health probes and terminal AI failure signals."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal
from urllib.parse import urlsplit

from openai import APIConnectionError, APIStatusError, APITimeoutError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.services.factory_alerts import FactoryAlertNotifier

logger = logging.getLogger(__name__)
AIReason = Literal["quota", "timeout", "unavailable", "empty"]
Product = Literal["menu", "gift"]
_PRODUCTS = {"menu": "Меню", "gift": "Карта желаний"}
_AI_REASONS = {
    "quota": "ИИ исчерпал квоту. Проверьте лимиты провайдера.",
    "timeout": "ИИ не ответил в отведённое время. Проверьте статус провайдера.",
    "unavailable": "ИИ недоступен после попыток обработки. Проверьте статус провайдера.",
    "empty": "ИИ не вернул пригодный результат. Проверьте заказ в Mini CRM.",
}
_QUOTA_CODES = {"insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached"}
_notifier: ContextVar[FactoryAlertNotifier | None] = ContextVar("foodporn_critical_notifier", default=None)


class AIResultUnavailable(RuntimeError):
    """Provider call finished but left the required production result empty."""


def critical_recipient(settings) -> tuple[int, ...]:
    """Do not fan personal incident messages out to multiple admin accounts."""
    allowed = tuple(dict.fromkeys(uid for uid in settings.admin_telegram_ids if uid > 0))
    selected = getattr(settings, "critical_alert_telegram_id", 0)
    if selected:
        return (selected,) if selected in allowed else ()
    return allowed if len(allowed) == 1 else ()


@contextmanager
def bind_critical_notifier(notifier: FactoryAlertNotifier) -> Iterator[None]:
    token = _notifier.set(notifier)
    try:
        yield
    finally:
        _notifier.reset(token)


def ai_failure_reason(exc: BaseException) -> AIReason | None:
    """Classify typed provider errors only; do not forward provider text or data."""
    current: BaseException | None = exc
    visited: set[int] = set()
    for _ in range(6):
        if current is None or id(current) in visited:
            break
        visited.add(id(current))
        if isinstance(current, AIResultUnavailable):
            return "empty"
        if isinstance(current, APITimeoutError):
            return "timeout"
        if isinstance(current, APIConnectionError):
            return "unavailable"
        if isinstance(current, APIStatusError):
            code = getattr(current, "code", None)
            if isinstance(code, str) and code in _QUOTA_CODES:
                return "quota"
            if current.status_code in {408, 504}:
                return "timeout"
            if current.status_code in {401, 403, 429} or current.status_code >= 500:
                return "unavailable"
            # A rejected photo or malformed request isn't a provider outage.
            return None
        current = current.__cause__
    return None


async def report_terminal_ai(product: Product, reason: AIReason | None) -> bool:
    notifier = _notifier.get()
    if reason is None or notifier is None:
        return False
    key = "ai:quota" if reason == "quota" else f"ai:{product}:{reason}"
    return await notifier.notify(
        key, f"🚨 Food_Porn · {_PRODUCTS[product]}\n{_AI_REASONS[reason]}\n"
        "Текущая попытка завершилась без результата. Не запускайте повторную оплату.",
    )


def needs_active_database_probe(database_url: str) -> bool:
    """Avoid waking usage-metered external databases with a recurring SELECT 1."""
    try:
        host = (urlsplit(database_url).hostname or "").lower()
    except ValueError:
        return False
    return host.endswith(".railway.internal")


class DatabaseWatchdog:
    INTERVAL_SECONDS = 20
    OUTAGE_SECONDS = 60
    CHECK_TIMEOUT = 5

    def __init__(
        self, check: Callable[[], Awaitable[None]], notifier: FactoryAlertNotifier,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._check = check
        self._notifier = notifier
        self._clock = clock
        self._failed_at: float | None = None
        self._failures = 0
        self._healthy_checks = 0
        self._alerted = False
        self._task: asyncio.Task | None = None

    async def sample(self) -> None:
        try:
            async with asyncio.timeout(self.CHECK_TIMEOUT):
                await self._check()
        except (TimeoutError, OSError, DBAPIError) as exc:
            self._healthy_checks = 0
            self._failures += 1
            now = self._clock()
            if self._failed_at is None:
                self._failed_at = now
            if not self._alerted and self._failures >= 3 and now - self._failed_at >= self.OUTAGE_SECONDS:
                # Deliberately do not include exception strings in Telegram.
                reason = (
                    "Провайдер базы отклонил подключение: исчерпан лимит."
                    if "has exceeded the quota" in str(exc).casefold()
                    else "База данных не отвечает проверкам."
                )
                self._alerted = await self._notifier.notify(
                    "database:down", "🚨 Food_Porn · PostgreSQL\n"
                    f"{reason} Бот не может надёжно обработать команды. Проверьте Railway.",
                )
            return

        self._failed_at = None
        self._failures = 0
        if self._alerted:
            self._healthy_checks += 1
            if self._healthy_checks >= 2:
                delivered = await self._notifier.notify(
                    "database:recovered", "✅ Food_Porn · PostgreSQL снова отвечает. Проверьте /start.",
                )
                if delivered:
                    self._alerted = False
                    self._healthy_checks = 0

    async def _run(self) -> None:
        while True:
            try:
                await self.sample()
            except Exception as exc:
                logger.warning("Critical DB probe could not run (%s)", type(exc).__name__)
            await asyncio.sleep(self.INTERVAL_SECONDS)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="foodporn-database-watchdog")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


async def check_database(session_factory) -> None:
    async with session_factory() as session:
        await session.execute(text("SELECT 1"))


async def check_alert_delivery() -> bool:
    notifier = _notifier.get()
    if notifier is None:
        return False
    return await notifier.notify("delivery:test", "🔔 Food_Porn · Тестовое оповещение. Аварии нет.")
