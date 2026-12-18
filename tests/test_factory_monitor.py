"""Storage monitor checks actual usage and notifies configured owners."""
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.models import AppSetting
from app.services.factory_monitor import (
    DiskAlertPolicy,
    FactoryStorageMonitor,
    save_disk_alert_policy,
)


@pytest.mark.asyncio
async def test_disk_monitor_alerts_on_high_pressure(tmp_path):
    bot = AsyncMock()
    monitor = FactoryStorageMonitor(bot, tmp_path, (42,))
    with patch("app.services.factory_monitor.shutil.disk_usage", return_value=(100, 86, 14)):
        assert await monitor.check_once() == 86
        assert await monitor.check_once() == 86
    assert bot.send_message.await_count == 1


@pytest.mark.asyncio
async def test_disk_monitor_handles_missing_storage(tmp_path):
    bot = AsyncMock()
    monitor = FactoryStorageMonitor(bot, tmp_path / "missing", (42,))
    assert await monitor.check_once() is None
    bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_monitor_lifecycle(tmp_path):
    bot = AsyncMock()
    monitor = FactoryStorageMonitor(bot, tmp_path, (), interval_seconds=60)
    await monitor.start()
    await monitor.start()
    await monitor.stop()


@pytest.mark.asyncio
async def test_volume_warning_is_strict_quiet_across_restarts_and_rearms(tmp_path, monkeypatch):
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "disk-alert.db"))
    sessions = async_sessionmaker(engine)
    async with engine.begin() as connection:
        await connection.run_sync(AppSetting.__table__.create)

    bot = AsyncMock()
    used = 7500
    monkeypatch.setattr("app.services.factory_monitor.shutil.disk_usage", lambda _: (10000, used, 10000 - used))
    try:
        monitor = FactoryStorageMonitor(bot, tmp_path, (42,), session_factory=sessions)
        assert await monitor.check_once() == 75
        bot.send_message.assert_not_awaited()

        used = 7501
        await monitor.check_once()
        assert bot.send_message.await_count == 1
        assert bot.send_message.await_args.args[0] == 42
        assert "75,01%" in bot.send_message.await_args.args[1]

        # Deployment/restart or a more full disk should not repeat the same incident.
        restarted = FactoryStorageMonitor(bot, tmp_path, (42,), session_factory=sessions)
        for sample in (8400, 9900, 7450, 7700):
            used = sample
            await restarted.check_once()
        assert bot.send_message.await_count == 1

        # Return quietly well below the threshold, then warn on a new crossing.
        used = 7300
        await restarted.check_once()
        used = 7600
        await restarted.check_once()
        assert bot.send_message.await_count == 2

        async with sessions() as session:
            await save_disk_alert_policy(session, DiskAlertPolicy(False, 75))
        used = 9900
        await restarted.check_once()
        assert bot.send_message.await_count == 2

        async with sessions() as session:
            await save_disk_alert_policy(session, DiskAlertPolicy(True, 82))
        used = 8200
        altered = FactoryStorageMonitor(bot, tmp_path, (42,), session_factory=sessions)
        await altered.check_once()
        assert bot.send_message.await_count == 2
        used = 8300
        await altered.check_once()
        assert bot.send_message.await_count == 3
        assert "порог 82%" in bot.send_message.await_args.args[1]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_alerts_measure_declared_volume_and_do_not_fall_back_when_unmounted(tmp_path, monkeypatch):
    mount = tmp_path / "volume"
    mount.mkdir()
    fallback = tmp_path / "storage"
    fallback.mkdir()
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(mount))
    usage = AsyncMock()
    with patch("app.services.factory_monitor._mountpoint", return_value=False), patch(
        "app.services.factory_monitor.shutil.disk_usage", usage,
    ):
        bot = AsyncMock()
        monitor = FactoryStorageMonitor(bot, fallback, (42,))
        assert await monitor.check_once() is None
        usage.assert_not_called()
        bot.send_message.assert_not_awaited()
    with patch("app.services.factory_monitor._mountpoint", return_value=True), patch(
        "app.services.factory_monitor.shutil.disk_usage", return_value=(100, 15, 85),
    ) as usage:
        assert await monitor.check_once() == 15
        usage.assert_called_once_with(mount)
        bot.send_message.assert_not_awaited()
