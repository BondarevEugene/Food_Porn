"""Gift package flows through owner auth, immutable quote, and safe checkout."""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from fastapi import FastAPI, Header
from sqlalchemy import MetaData, func, insert, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend_gift as gift_ui
from app.config import Settings
from app.database.models import AppSetting, WayForPayPayment
from app.little_legend import order_quotes as quotes
from app.little_legend import router as api
from app.little_legend.gift_package import (
    BASE_PRICE_KEY,
    GIFT_SURCHARGE_KEY,
    approved_cover_preview_job,
)
from app.little_legend.gift_package import (
    test_gift_checkout_enabled as sandbox_allowed,
)
from app.little_legend.illustration_queue_store import IllustrationJob, illustration_jobs
from app.little_legend.payment_entitlement import receipts
from app.little_legend.payment_reconciliation import inspect_book_payments
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID
from app.little_legend.refund_journal import refund_entries
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript
from app.little_legend.writer_queue import JobStatus

OWNER = 123
STORY = 5
SETTINGS = Settings(_env_file=None, app_env="pilot", wayforpay_test_mode=False, public_base_url="https://example.org")


def sample_draft():
    graph = build_graph(["Герой і сигнал"])
    return api.StoryDraft(
        hero="Мира", graph=graph,
        manuscript=StoryManuscript(hero_name="Мира", parent_approved=True, chapters=[
            ChapterDraft(scene_id=graph.nodes[0].id, text="Мира нашла ключ.", revision=3, approved=True),
        ]),
    )


def sample_job(story=STORY, *, scene="scene_1", revision=3, owner=OWNER):
    return IllustrationJob(
        job_id=f"illustration-{story}-{scene}", story_id=story, owner_id=owner, scene_id=scene,
        expected_revision=revision, status=JobStatus.COMPLETED, estimated_cost_usd=.04,
    )


@pytest.fixture
async def db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    meta = MetaData()
    for table in (
        api.stories, quotes.order_quotes, AppSetting.__table__, illustration_jobs,
        receipts, refund_entries, WayForPayPayment.__table__,
    ):
        table.to_metadata(meta)
    async with engine.begin() as conn:
        await conn.run_sync(meta.create_all)
        now = datetime.now(UTC)
        draft = sample_draft()
        for story in (2, STORY, 6, 7):
            await conn.execute(insert(api.stories).values(
                id=story, owner_id=OWNER, data=draft.model_dump_json(),
                title=draft.title, hero=draft.hero, updated_at=now,
            ))
            if story == 7:
                continue
            job = sample_job(story, revision=2 if story == 6 else 3)
            await conn.execute(insert(illustration_jobs).values(
                job_id=job.job_id, story_id=story, owner_id=OWNER, status=job.status.value,
                scene_id=job.scene_id, payload=job.model_dump_json(), created_at=now, updated_at=now,
            ))
        await conn.execute(insert(AppSetting), [
            {"key": BASE_PRICE_KEY, "value": "129"},
            {"key": GIFT_SURCHARGE_KEY, "value": "49"},
        ])
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(api, "async_session_maker", factory)
    monkeypatch.setattr(quotes, "async_session_maker", factory)
    monkeypatch.setattr(gift_ui, "async_session_maker", factory)
    monkeypatch.setattr(gift_ui, "_language", AsyncMock(return_value="ru"))
    monkeypatch.setattr(gift_ui, "get_settings", lambda: SETTINGS)
    monkeypatch.setattr("app.config.get_settings", lambda: SETTINGS)
    monkeypatch.setenv("APP_ENV", "pilot")
    try:
        yield factory
    finally:
        await engine.dispose()


def gift_selection(**changes):
    return {
        "package": "gift", "dedication": "  Для Миры •  пусть сбудется! ",
        "expected_base_minor": 12900, "expected_surcharge_minor": 4900,
        **changes,
    }


async def header_owner(x_test_owner: int = Header(default=OWNER)):
    return x_test_owner


@pytest.mark.asyncio
async def test_api_freezes_one_price_and_never_exposes_dedication(db):
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api._owner] = header_owner
    url = f"/little-legend/api/stories/{STORY}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(f"{url}/gift-options", headers={"x-test-owner": "444"})).status_code == 404
        opts = await client.get(f"{url}/gift-options")
        assert [(p["package"], p["price_minor"]) for p in opts.json()["offers"]] == [
            ("standard", 12900), ("gift", 17800),
        ]
        for n in (2, 6, 7):
            blocked = await client.post(f"/little-legend/api/stories/{n}/order-quotes/digital", json=gift_selection())
            assert blocked.status_code == 409
        stale = await client.post(f"{url}/order-quotes/digital", json=gift_selection(expected_surcharge_minor=4800))
        assert stale.status_code == 409
        assert stale.json()["detail"] == "book_price_changed"
        assert (await client.post(f"{url}/order-quotes/digital", json=gift_selection(dedication="\u202e"))).status_code == 422
        response = await client.post(f"{url}/order-quotes/digital", json=gift_selection())
        assert response.status_code == 200, response.text
        row = response.json()
        assert row["package"] == "gift" and row["base_price_minor"] == 12900
        assert row["gift_surcharge_minor"] == 4900 and row["price_minor"] == 17800
        assert not row["payment_enabled"] and not row["production_enabled"]
        assert "dedication" not in row and "Для Миры" not in response.text
        async with db.begin() as session:
            await session.execute(update(AppSetting).where(AppSetting.key == GIFT_SURCHARGE_KEY).values(value="75"))
        assert (await client.post(f"{url}/order-quotes/digital", json=gift_selection())).json() == row
        assert (await client.post(f"{url}/order-quotes/digital")).status_code == 409
        assert (await client.get(f"{url}/gift-options")).json()["quote"] == row
        checkout = await client.post(f"/little-legend/api/order-quotes/{row['id']}/checkout")
        assert checkout.status_code == 409
    async with db() as session:
        stored = (await session.execute(select(quotes.order_quotes))).mappings().one()
        assert stored["dedication"] == "Для Миры • пусть сбудется!"
        report = await inspect_book_payments(session, row["id"])
        assert report["package"] == "gift" and report["base_price_minor"] == 12900
        assert report["gift_surcharge_minor"] == 4900 and report["price_minor"] == 17800
        assert "посвящение" not in repr(report) and "Для Миры" not in repr(report)
        assert report["attempts"] == []
        assert await session.scalar(select(func.count(receipts.c.quote_id))) == 0


def callback(data: str, user=OWNER, *, chat_type="private"):
    message = SimpleNamespace(
        chat=SimpleNamespace(id=user, type=chat_type), answer=AsyncMock(), from_user=SimpleNamespace(id=user),
    )
    return SimpleNamespace(data=data, from_user=message.from_user, answer=AsyncMock(), message=message)


@pytest.mark.asyncio
async def test_telegram_cover_to_confirmed_gift_creates_no_payment(db):
    state = FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=OWNER, user_id=OWNER))
    cover = gift_ui.cover_package_keyboard(STORY, "ru")
    options = callback(cover.inline_keyboard[0][0].callback_data)
    await gift_ui.show_packages(options)
    sent = options.message.answer.await_args
    assert "178,00 ₴" in sent.args[0]
    buttons = sent.kwargs["reply_markup"].inline_keyboard
    gift_button = next(btn for (btn,) in buttons if btn.callback_data.startswith("ll:gift:dedication"))
    await gift_ui.start_dedication(callback(gift_button.callback_data), state)
    draft = callback("n/a").message
    draft.text = "Для Миры <3"
    await gift_ui.read_dedication(draft, state)
    sent = draft.answer.await_args
    assert "Для Миры &lt;3" in sent.args[0]
    confirm = sent.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    async with db() as session:
        assert await session.scalar(select(func.count(quotes.order_quotes.c.id))) == 0
    group = callback(confirm, chat_type="group")
    await gift_ui.confirm_gift(group, state)
    assert group.answer.await_args.kwargs["show_alert"]
    private = callback(confirm)
    await gift_ui.confirm_gift(private, state)
    assert "Счёт №" in private.message.answer.await_args.args[0]
    assert not await state.get_state()
    async with db() as session:
        saved = (await session.execute(select(quotes.order_quotes))).mappings().one()
        assert saved["dedication"] == "Для Миры <3"
        assert await session.scalar(select(func.count(WayForPayPayment.id))) == 0


def test_cover_must_match_owner_and_revision_and_preserve_dedicated_art():
    regular = sample_job()
    dedicated = sample_job(scene=PILOT_COVER_SCENE_ID)

    def selected(jobs):
        return approved_cover_preview_job(sample_draft(), jobs, story_id=STORY, owner_id=OWNER)

    assert selected([regular]) == regular
    assert selected([regular, dedicated]) == dedicated
    assert selected([regular, dedicated.model_copy(update={"expected_revision": 2})]) is None
    assert selected([regular.model_copy(update={"owner_id": 444})]) is None


@pytest.mark.parametrize(("mode", "merchant", "secret", "expected"), [
    (True, "", "", True),
    (True, "live_merchant", "live_key", False),
    (True, "", "live_key", False),
    (False, "", "", False),
])
def test_gift_checkout_never_uses_non_test_merchant(mode, merchant, secret, expected):
    settings = Settings(
        _env_file=None, wayforpay_test_mode=mode,
        wayforpay_merchant_account=merchant, wayforpay_merchant_secret_key=secret,
    )
    assert sandbox_allowed(settings) == expected


@pytest.mark.asyncio
async def test_gift_checkout_creates_only_test_attempt_for_exact_total(db, monkeypatch):
    from app.services.wayforpay import TEST_MERCHANT_ACCOUNT

    settings = Settings(
        _env_file=None, app_env="pilot", wayforpay_test_mode=True, public_base_url="https://example.org",
    )
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api._owner] = header_owner
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        result = await client.post(
            f"/little-legend/api/stories/{STORY}/order-quotes/digital", json=gift_selection(),
        )
        assert result.status_code == 200
        quote = result.json()
        url = f"/little-legend/api/order-quotes/{quote['id']}/checkout"
        denied = await client.post(url, headers={"x-test-owner": "444"})
        assert denied.status_code == 404
        first = await client.post(url)
        again = await client.post(url)
        assert first.status_code == 200, first.text
        assert again.json() == first.json()
    async with db() as session:
        from app.services.wayforpay import WayForPayService

        saved = (await session.execute(select(WayForPayPayment))).scalars().one()
        assert saved.test_mode and saved.status == "pending" and saved.amount == 178
        merchant = WayForPayService(settings).form_fields(saved)["merchantAccount"]
        assert merchant == TEST_MERCHANT_ACCOUNT
        assert await session.scalar(select(func.count(receipts.c.quote_id))) == 0


@pytest.mark.asyncio
async def test_little_legend_no_live_issue_and_no_unsafe_test_link(db):
    from app.services.wayforpay import WayForPayError, WayForPayService

    configs = (
        Settings(_env_file=None, app_env="production", wayforpay_test_mode=False),
        Settings(
            _env_file=None, app_env="pilot", wayforpay_test_mode=True,
            wayforpay_merchant_account="live_merchant",
        ),
    )
    async with db() as session:
        for settings in configs:
            service = WayForPayService(settings)
            with pytest.raises(WayForPayError, match="not enabled|sandbox merchant"):
                await service.create_checkout(
                    session, telegram_user_id=OWNER, product="little_legend", reference_id=1,
                    description="Must not create a real checkout",
                )
        assert await session.scalar(select(func.count(WayForPayPayment.id))) == 0
