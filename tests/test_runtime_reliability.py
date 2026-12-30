import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import main
from app.database.models import Base, Customer, Language, Menu, MenuStatus
from app.database.repositories import MenuRepository
from app.services.menu_processing_lease import MenuProcessingLease
from app.services.runtime_readiness import RuntimeReadiness
from app.workers.menu_pipeline import MenuPipeline
from scripts.check_repository_artifacts import forbidden


@pytest.mark.parametrize("path", [
    "storage/miniapp_jobs/test/job.json", "storage/wallpapers/demo/output.png",
    "storage/demo/new-private.jpg", "venv/foo.py", "config/.env.local", "my.key",
])
def test_repo_policy_blocks_private_artifacts(path):
    assert forbidden(path)


@pytest.mark.parametrize("path", [
    ".env.example", "app/render/assets/kids/kids_race.jpg",
    "storage/demo/item_12.jpg", "storage/generated/.gitkeep", "tests/test_demo.py",
])
def test_repo_policy_allows_published_source(path):
    assert not forbidden(path)


async def test_dispatch_recovery_is_opt_in_and_deduplicated(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'recovery.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        customer = Customer(telegram_user_id=42, name="Test", phone="+380000000000",
                            language=Language.RU, country="UA", city="Kyiv")
        session.add(customer)
        await session.commit()
        repo = MenuRepository(session)
        pending = await repo.create(customer)
        await repo.set_status(pending.id, MenuStatus.QUEUED)
        legacy = Menu(customer_id=customer.id, status=MenuStatus.QUEUED, dispatch_pending=False)
        completed = Menu(customer_id=customer.id, status=MenuStatus.COMPLETED, dispatch_pending=True)
        session.add_all([legacy, completed])
        await session.commit()
        pending_id = pending.id
    pipeline = object.__new__(MenuPipeline)
    pipeline.session_factory = factory
    pipeline.queue = asyncio.Queue()
    pipeline._active_menu_ids = set()
    pipeline._queued_menu_ids = set()
    assert await pipeline.recover_pending_once() == 1
    assert await pipeline.recover_pending_once() == 0
    assert await pipeline.queue.get() == (pending_id, True)
    pipeline.queue.task_done()
    await engine.dispose()


async def test_recovery_claim_has_pending_fence_and_clears_marker():
    from sqlalchemy.dialects import postgresql

    session = MagicMock()
    session.execute = AsyncMock(return_value=SimpleNamespace(rowcount=0))
    session.commit = AsyncMock()
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=session)
    ctx.__aexit__ = AsyncMock(return_value=None)
    lease = MenuProcessingLease(lambda: ctx, 123)
    lease.require_pending = True
    assert not await lease.acquire()
    stmt = session.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "menus.dispatch_pending IS true" in sql and "menus.status =" in sql
    assert stmt.compile(dialect=postgresql.dialect()).params["dispatch_pending"] is False


async def test_readiness_caches_db_failures_and_checks_worker():
    poll = MagicMock(done=lambda: False)
    recovery = MagicMock(done=lambda: False)
    pipeline = SimpleNamespace(diagnostics=lambda: {"workers_running": 1, "workers_configured": 1},
                               _recovery_task=recovery)
    db = AsyncMock(side_effect=RuntimeError("private connection details"))
    now = [0]
    r = RuntimeReadiness(db, clock=lambda: now[0])
    assert not await r.ready(pipeline, poll)
    assert not await r.ready(pipeline, poll)
    assert db.await_count == 1
    now[0] = 16
    db.side_effect = None
    assert await r.ready(pipeline, poll)
    recovery.done = lambda: True
    assert not await r.ready(pipeline, poll)
    assert db.await_count == 2


async def test_readiness_endpoint_without_runtime_is_unavailable(monkeypatch):
    monkeypatch.setattr(main.app.state, "readiness", None, raising=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
        assert (await client.get("/health")).status_code == 200
        response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


async def test_readiness_timeout_fails_closed():
    async def slow():
        await asyncio.sleep(1)

    assert not await RuntimeReadiness(slow, timeout=.001).database_ready()
