"""Запуск Food_Porn: Telegram, Mini App, платежные API и SQLAdmin.

Импорт ``main.app`` подключает HTTP-маршруты, но не запускает polling или
воркеры. Для запуска всей системы используйте ``python launcher.py start``.
SQLAdmin и его приложение создаются только в ``app.admin_app``.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import signal
import socket
import sys
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AsyncExitStack, contextmanager
from types import FrameType

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, MenuButtonCommands
from fastapi.responses import JSONResponse

from app.admin_app import app
from app.admin_app import engine as admin_engine
from app.api.wayforpay import router as wayforpay_api_router
from app.bot.handlers import gift_history, little_legend, menu, payment, registration, stars, start
from app.bot.handlers.admin import router as admin_router
from app.bot.handlers.critical_alerts import router as critical_alerts_router
from app.bot.handlers.portmone_sandbox import router as portmone_sandbox_router
from app.bot.handlers.wallpaper import router as wallpaper_router
from app.bot.handlers.wayforpay import router as wayforpay_bot_router
from app.channels.router import router as channels_router
from app.config import Settings, get_settings
from app.crm.quality_signals import QualitySignals
from app.database.session import Database
from app.little_legend.router import router as little_legend_web_router
from app.miniapp.api import router as miniapp_router
from app.services.critical_operations import (
    DatabaseWatchdog,
    bind_critical_notifier,
    check_database,
    critical_recipient,
    needs_active_database_probe,
)
from app.services.emergency_storage import prune_before
from app.services.factory_alerts import FactoryAlertNotifier
from app.services.factory_monitor import FactoryStorageMonitor
from app.services.fleet_heartbeat import FleetHeartbeat
from app.services.openai_costs import OpenAICostSynchronizer
from app.services.runtime_readiness import RuntimeReadiness
from app.services.scheduled_delivery import ScheduledDeliveryWorker
from app.services.video_retention import VideoRetentionWorker
from app.services.wayforpay_delivery import WayForPayDeliveryWorker
from app.workers.menu_pipeline import MenuPipeline
from src.payment.portmone.router import router as portmone_router

logger = logging.getLogger(__name__)

WEB_HOST = "0.0.0.0"
WEB_START_TIMEOUT = 30.0
SHUTDOWN_TIMEOUT = 15.0

# Сохраняем объект приложения, его авторизацию и startup-обработчики.
app.include_router(portmone_router)
app.include_router(wayforpay_api_router)
app.include_router(miniapp_router)
app.include_router(little_legend_web_router)
app.include_router(channels_router)


@app.get("/health", include_in_schema=False)
async def healthcheck() -> dict[str, str]:
    """Быстрая Railway-проверка без обращений к Telegram, OpenAI и базе."""
    return {"status": "ok", "service": "food-porn"}


@app.get("/ready", include_in_schema=False)
async def readiness() -> JSONResponse:
    checker = getattr(app.state, "readiness", None)
    ok = checker is not None and await checker.ready(
        getattr(app.state, "pipeline", None), getattr(app.state, "telegram_polling_task", None),
    )
    return JSONResponse({"status": "ready" if ok else "unavailable"},
                        status_code=200 if ok else 503, headers={"Cache-Control": "no-store"})


class ApplicationServer(uvicorn.Server):
    """Сигналами управляет bootstrap, а не отдельный HTTP-сервер."""

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def configure_logging(log_level: str) -> None:
    level = getattr(logging, log_level.upper(), logging.INFO)
    if not isinstance(level, int):
        level = logging.INFO
    stdout = logging.StreamHandler(sys.stdout)
    stdout.addFilter(lambda record: record.levelno < logging.WARNING)
    stderr = logging.StreamHandler(sys.stderr)
    stderr.setLevel(logging.WARNING)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        handlers=[stdout, stderr],
    )
    # Third-party HTTP debug/INFO messages may contain signed URLs and do not
    # represent business events. Keep warnings/errors and structured service logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    # Не заменяем обработчики, которые мог установить launcher.
    logging.getLogger().setLevel(level)


def resolve_web_port(settings: Settings) -> int:
    """Возвращает порт Railway либо локальный MINIAPP_PORT."""
    raw_port = os.environ.get("PORT") or settings.miniapp_port or 8000
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"Invalid web port: {raw_port!r}") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError(f"Web port is outside 1..65535: {port}")
    return port


def reserve_miniapp_port(port: int) -> socket.socket:
    """Резервирует порт до обращения к Telegram и создания воркеров."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # На Windows запрещаем второму процессу занять тот же адрес.
        # SO_REUSEADDR здесь намеренно не используется.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind((WEB_HOST, port))
        listener.listen(socket.SOMAXCONN)
        listener.setblocking(False)
    except OSError as exc:
        listener.close()
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            raise RuntimeError(
                f"Mini App port {port} is already in use. Stop that process or choose "
                "MINIAPP_PORT and point the Cloudflare tunnel to the same port."
            ) from exc
        raise RuntimeError(f"Cannot bind Mini App to {WEB_HOST}:{port}: {exc}") from exc
    return listener


def create_dispatcher(settings: Settings, database: Database, pipeline: MenuPipeline) -> Dispatcher:
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.message.outer_middleware(QualitySignals(database.session_factory))
    dispatcher.callback_query.outer_middleware(QualitySignals(database.session_factory))
    dispatcher["settings"] = settings
    dispatcher["session_factory"] = database.session_factory
    dispatcher["pipeline"] = pipeline
    # Порядок важен: сохраняем приоритет обработчиков действующего бота.
    dispatcher.include_routers(
        critical_alerts_router,
        admin_router,
        start.router,
        gift_history.router,
        # Provider receipts must win over catch-all handlers for an active order step.
        stars.router,
        little_legend.router,
        registration.router,
        menu.router,
        wallpaper_router,
        portmone_sandbox_router,
        wayforpay_bot_router,
        payment.router,
    )
    return dispatcher


async def configure_telegram(bot: Bot, settings: Settings) -> None:
    commands = [
        BotCommand(command="start", description="Відкрити головне меню"),
        BotCommand(command="examples", description="Приклади меню та подарунків"),
        BotCommand(command="history", description="Мої гастрономічні замовлення"),
        BotCommand(command="admin", description="Панель керування"),
    ]
    await bot.set_my_commands(commands)
    # The native command button remains visible even when the Mini App is configured.
    await bot.set_chat_menu_button(menu_button=MenuButtonCommands())


@contextmanager
def shutdown_signals(stop_event: asyncio.Event) -> Iterator[None]:
    """Общий обработчик Ctrl+C / SIGTERM, включая Windows."""
    loop = asyncio.get_running_loop()
    previous = {}

    def request_shutdown(signum: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop_event.set)

    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        signals.append(signal.SIGBREAK)
    try:
        for signum in signals:
            previous[signum] = signal.signal(signum, request_shutdown)
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


async def close_resource(name: str, close: Callable[[], Awaitable[object]]) -> None:
    """Ошибка одной очистки не мешает закрыть остальные ресурсы."""
    try:
        async with asyncio.timeout(SHUTDOWN_TIMEOUT):
            await close()
    except TimeoutError:
        logger.error("Shutdown timeout: %s", name)
    except Exception:
        logger.exception("Could not close %s", name)


async def serve_web(server: uvicorn.Server, listener: socket.socket) -> None:
    try:
        await server.serve(sockets=[listener])
    except SystemExit as exc:
        # Uvicorn может вызвать sys.exit при ошибке ASGI startup.
        # Превращаем это в обычную ошибку, чтобы bootstrap освободил ресурсы.
        raise RuntimeError(f"Web server startup failed (exit={exc.code})") from exc


async def wait_for_web_start(
    server: uvicorn.Server, web_task: asyncio.Task[None], stop_event: asyncio.Event
) -> bool:
    async with asyncio.timeout(WEB_START_TIMEOUT):
        while not server.started:
            if web_task.done():
                await web_task
                raise RuntimeError("Web server stopped before startup completed")
            if stop_event.is_set():
                return False
            await asyncio.sleep(0.05)
    return True


async def stop_services(
    server: uvicorn.Server,
    dispatcher: Dispatcher,
    web_task: asyncio.Task[None],
    poll_task: asyncio.Task[None] | None,
) -> None:
    server.should_exit = True
    if poll_task is not None and not poll_task.done():
        await close_resource("Telegram polling", dispatcher.stop_polling)

    tasks = [web_task]
    if poll_task is not None:
        tasks.append(poll_task)
    _, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_TIMEOUT)
    if pending:
        logger.warning("Cancelling services after shutdown timeout")
        server.force_exit = True
        for task in pending:
            task.cancel()
    # Забираем результаты и исключения всех задач, включая уже завершенные.
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for task, result in zip(tasks, results, strict=True):
        if isinstance(result, Exception):
            logger.error("Service %s stopped with an error: %s", task.get_name(), result)


async def run_services(
    server: uvicorn.Server, listener: socket.socket, bot: Bot, dispatcher: Dispatcher,
    *, fleet: FleetHeartbeat | None = None,
) -> None:
    stop_event = asyncio.Event()
    poll_task = None
    with shutdown_signals(stop_event):
        web_task = asyncio.create_task(serve_web(server, listener), name="foodporn-web")
        try:
            if not await wait_for_web_start(server, web_task, stop_event):
                return
            if stop_event.is_set():
                return
            poll_task = asyncio.create_task(
                dispatcher.start_polling(
                    bot,
                    allowed_updates=dispatcher.resolve_used_update_types(),
                    handle_signals=False,
                    close_bot_session=False,
                ),
                name="foodporn-telegram",
            )
            app.state.telegram_polling_task = poll_task
            stop_task = asyncio.create_task(stop_event.wait(), name="foodporn-shutdown")
            fleet_task = (
                asyncio.create_task(fleet.run(bot), name="foodporn-fleet") if fleet else None
            )
            try:
                logger.info("Web server ready; Telegram polling starting")
                done, _ = await asyncio.wait(
                    {web_task, poll_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
                )
                # Ошибка сервиса не превращается в успешное завершение,
                # даже если одновременно пришел сигнал остановки.
                for task in (web_task, poll_task):
                    if task in done:
                        await task
                        if not stop_event.is_set():
                            raise RuntimeError(f"Service {task.get_name()} stopped unexpectedly")
            finally:
                stop_task.cancel()
                if fleet_task is not None:
                    fleet_task.cancel()
                    await asyncio.gather(fleet_task, return_exceptions=True)
                await asyncio.gather(stop_task, return_exceptions=True)
        finally:
            app.state.telegram_polling_task = None
            logger.info("Stopping Telegram polling and web server...")
            await stop_services(server, dispatcher, web_task, poll_task)


def clear_runtime_state() -> None:
    app.state.pipeline = None
    app.state.bot = None
    app.state.readiness = None
    app.state.telegram_polling_task = None
    app.state.openai_cost_sync = None
    app.state.scheduled_delivery = None
    app.state.factory_storage_monitor = None
    app.state.wayforpay_delivery = None
    app.state.video_retention = None


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.validate_runtime()
    settings.ensure_directories()
    cutoff = os.getenv("MENU_STORAGE_PRUNE_BEFORE", "")
    if cutoff:
        prune_before(settings.storage_root, cutoff)
    web_port = resolve_web_port(settings)
    logger.info("Starting Food_Porn | environment=%s | web_port=%s", settings.app_env, web_port)

    # Каждый созданный ресурс сразу получает обработчик очистки.
    # Выход из стека работает и при ошибке на любом этапе запуска.
    async with AsyncExitStack() as resources:
        listener = reserve_miniapp_port(web_port)
        resources.callback(listener.close)

        database = Database(settings)
        resources.push_async_callback(close_resource, "database", database.close)
        if admin_engine is not database.engine:
            resources.push_async_callback(close_resource, "admin database", admin_engine.dispose)

        bot = Bot(
            token=settings.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        resources.push_async_callback(close_resource, "Telegram session", bot.session.close)

        critical_ids = critical_recipient(settings)
        logger.info("Personal critical alerts: %s", "enabled" if critical_ids else "disabled")
        critical = FactoryAlertNotifier(lambda uid, msg: bot.send_message(uid, msg), critical_ids)
        resources.enter_context(bind_critical_notifier(critical))
        if critical_ids and needs_active_database_probe(getattr(settings, "database_url", "")):
            db_notifier = FactoryAlertNotifier(
                lambda uid, msg: bot.send_message(uid, msg), critical_ids, cooldown_seconds=60,
            )
            watchdog = DatabaseWatchdog(lambda: check_database(database.session_factory), db_notifier)
            resources.push_async_callback(close_resource, "database watchdog", watchdog.stop)
            watchdog.start()


        storage_monitor = FactoryStorageMonitor(
            bot, settings.storage_root, settings.admin_telegram_ids, session_factory=database.session_factory,
        )
        resources.push_async_callback(close_resource, "factory storage monitor", storage_monitor.stop)
        await storage_monitor.start()

        financial_notifier = FactoryAlertNotifier(
            lambda uid, message: bot.send_message(uid, message),
            settings.admin_telegram_ids,
        )
        cost_sync = OpenAICostSynchronizer(
            settings, database.session_factory, notifier=financial_notifier,
        )
        resources.push_async_callback(close_resource, "OpenAI cost synchronizer", cost_sync.stop)
        await cost_sync.start()
        scheduled_delivery = ScheduledDeliveryWorker(database.session_factory)
        resources.push_async_callback(
            close_resource, "scheduled gift delivery", scheduled_delivery.stop
        )
        await scheduled_delivery.start()

        wayforpay_delivery = WayForPayDeliveryWorker(database.session_factory, bot, settings)
        resources.push_async_callback(
            close_resource, "WayForPay delivery", wayforpay_delivery.stop
        )
        await wayforpay_delivery.start()

        video_retention = VideoRetentionWorker(database.session_factory)
        resources.push_async_callback(close_resource, "video retention", video_retention.stop)
        await video_retention.start()

        pipeline = MenuPipeline(
            bot=bot, settings=settings, session_factory=database.session_factory
        )
        resources.push_async_callback(close_resource, "menu pipeline", pipeline.stop)
        dispatcher = create_dispatcher(settings, database, pipeline)
        resources.push_async_callback(close_resource, "FSM storage", dispatcher.fsm.close)

        app.state.pipeline = pipeline
        app.state.bot = bot
        app.state.readiness = RuntimeReadiness(lambda: check_database(database.session_factory))
        app.state.openai_cost_sync = cost_sync
        app.state.scheduled_delivery = scheduled_delivery
        app.state.factory_storage_monitor = storage_monitor
        app.state.wayforpay_delivery = wayforpay_delivery
        app.state.video_retention = video_retention
        resources.callback(clear_runtime_state)

        await configure_telegram(bot, settings)
        await pipeline.start()
        server = ApplicationServer(
            uvicorn.Config(
                app,
                host=WEB_HOST,
                port=web_port,
                log_level=settings.log_level.lower(),
                log_config=None,
                timeout_graceful_shutdown=SHUTDOWN_TIMEOUT,
            )
        )
        logger.info("Mini App: http://localhost:%s/miniapp | Admin: /admin", web_port)
        try:
            await run_services(server, listener, bot, dispatcher, fleet=FleetHeartbeat.from_settings(settings))
        except Exception:
            try:
                async with asyncio.timeout(5):
                    await critical.notify(
                        "service:critical",
                        "🚨 Food_Porn: Telegram polling or web service stopped unexpectedly. "
                        "Check Railway logs and Mini CRM.",
                    )
            except Exception:
                logger.exception("Could not send critical service failure alert")
            raise
    logger.info("Application stopped")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Application interrupted")
    except Exception:
        logger.exception("Application failed")
        raise SystemExit(1) from None
