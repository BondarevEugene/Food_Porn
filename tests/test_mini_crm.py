"""Mini CRM regressions: permissions, accounting, encryption and real DB writes."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.admin_app as webadmin
import main
from app.bot.handlers import admin, start
from app.config import Settings
from app.crm import integrations, login_tickets, router, security, service
from app.crm.models import Audit, CRMBase, Expense, Integration
from app.database.models import (
    AppSetting,
    Base,
    Customer,
    FileKind,
    GeneratedFile,
    GenerationStatus,
    ItemCategory,
    Language,
    Menu,
    MenuItem,
    MenuStatus,
    WallpaperOrder,
    WayForPayPayment,
)
from app.miniapp import api, auth
from app.services.admin_access import crm_url, has_admin_access


def signed(user_id=42, username=None):
    fields = {
        "auth_date": str(int(time.time())),
        "user": json.dumps({"id": user_id, "first_name": "Admin", "username": username}),
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", b"123:test", hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"Authorization": "tma " + urlencode(fields)}


@pytest.fixture
async def crm(tmp_path, monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "crm.db"))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(CRMBase.metadata.create_all)
    settings = Settings(
        _env_file=None,
        bot_token="123:test",
        admin_telegram_ids=(42,),
        default_vip_users=["VipPerson"],
        miniapp_url="https://example.org/miniapp",
        crm_encryption_key=SecretStr(Fernet.generate_key().decode()),
        admin_username="owner",
        admin_password=SecretStr("password-for-test"),
    )
    monkeypatch.setattr(login_tickets, "get_settings", lambda: settings)
    for module in (router, api, start, admin, security, webadmin):
        monkeypatch.setattr(module, "async_session_maker", factory)
    for module in (router, security, service, api, start, admin, webadmin, auth):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test", trust_env=False
    ) as client:
        yield SimpleNamespace(engine=engine, factory=factory, settings=settings, client=client)
    await engine.dispose()


async def seed(crm):
    async with crm.factory() as session:
        client = Customer(
            id=1,
            telegram_user_id=10,
            name="Client A",
            phone="+380000",
            language=Language.UK,
            country="Ukraine",
            city="Kyiv",
        )
        session.add(client)
        for identifier, paid, provider, amount, stars in [
            (1, True, "portmone", 100, None),
            (2, True, "vip_bypass", 500, None),
            (3, True, "telegram_stars", 250, 15),
            (4, False, None, 500, None),
            (5, True, None, 100, None),
        ]:
            session.add(
                Menu(
                    id=identifier,
                    customer_id=1,
                    status=MenuStatus.COMPLETED if paid else MenuStatus.DRAFT,
                    is_paid=paid,
                    payment_system=provider,
                    price_amount=Decimal(amount),
                    stars_amount=stars,
                )
            )
        session.add_all(
            [
                WallpaperOrder(
                    id=1,
                    telegram_user_id=77,
                    amount=Decimal(200),
                    mobile_path="a.png",
                    desktop_path="b.png",
                    paid=True,
                    payment_system="portmone",
                ),
                WallpaperOrder(
                    id=2,
                    telegram_user_id=88,
                    amount=Decimal(0),
                    mobile_path="a.png",
                    desktop_path="b.png",
                    paid=True,
                    payment_system="vip_bypass",
                ),
                Expense(
                    amount=Decimal(30),
                    currency="UAH",
                    category="api",
                    description="AI",
                    occurred_on=datetime.now(UTC).date(),
                    created_by="test",
                    request_id=str(uuid.uuid4()),
                ),
                Expense(
                    amount=Decimal(99),
                    currency="USD",
                    category="ads",
                    description="Ads",
                    occurred_on=datetime.now(UTC).date(),
                    created_by="test",
                    request_id=str(uuid.uuid4()),
                ),
            ]
        )
        await session.commit()


async def test_dynamic_vip_policy_and_revocation(crm):
    assert await has_admin_access(42, None, crm.settings, crm.factory)
    assert await has_admin_access(12, "@VIPPERSON", crm.settings, crm.factory)
    assert not await has_admin_access(13, "stranger", crm.settings, crm.factory)
    async with crm.factory() as session:
        session.add(AppSetting(key="vip_usernames", value="DifferentPerson"))
        await session.commit()
    assert not await has_admin_access(12, "VipPerson", crm.settings, crm.factory)
    assert await has_admin_access(12, "differentperson", crm.settings, crm.factory)
    assert await has_admin_access(42, None, crm.settings, crm.factory)


async def test_free_id_does_not_implicitly_grant_crm(crm):
    crm.settings.free_generation_telegram_ids = (90,)
    assert not await has_admin_access(90, None, crm.settings, crm.factory)


async def test_vip_button_in_legacy_menu_and_miniapp(crm, monkeypatch):
    user = SimpleNamespace(id=12, username="VipPerson", first_name="VIP")
    keyboard = await start.get_user_products_menu_keyboard(user, "ru")
    assert any(
        button.callback_data == "admin_home" for row in keyboard.inline_keyboard for button in row
    )
    state = SimpleNamespace(
        get_data=AsyncMock(return_value={}), clear=AsyncMock(), update_data=AsyncMock()
    )
    monkeypatch.setattr(start, "preferred_language", AsyncMock(return_value="ru"))
    message = SimpleNamespace(from_user=user, answer=AsyncMock(), answer_photo=AsyncMock(), text="🏠 Главное меню")
    await start.cmd_start(message, state)
    keyboard = message.answer_photo.call_args.kwargs["reply_markup"]
    assert any(
        button.callback_data == "admin_home"
        for row in keyboard.inline_keyboard
        for button in row
    )
    user.username = "stranger"
    await start.cmd_start(message, state)
    keyboard = message.answer_photo.call_args.kwargs["reply_markup"]
    assert not any(
        button.callback_data == "admin_home"
        for row in keyboard.inline_keyboard
        for button in row
    )


async def test_middleware_vip_and_no_username(crm):
    event = SimpleNamespace(
        from_user=SimpleNamespace(id=12, username="vipperson"), answer=AsyncMock()
    )
    handler = AsyncMock()
    await admin.AdminOnly()(handler, event, {})
    handler.assert_awaited_once()
    event.from_user = SimpleNamespace(id=13)
    await admin.AdminOnly()(handler, event, {})
    assert handler.await_count == 1
    event.answer.assert_awaited_once()


@pytest.mark.parametrize(
    "path",
    [
        "/dashboard",
        "/orders",
        "/customers",
        "/settings",
        "/expenses",
        "/ledger",
        "/integrations",
        "/audit",
        "/export/customers",
    ],
)
async def test_crm_rejects_unsigned_and_non_admin(crm, path):
    assert (await crm.client.get("/crm/api" + path)).status_code == 401
    assert (
        await crm.client.get("/crm/api" + path, headers=signed(99, "stranger"))
    ).status_code == 403


async def test_vip_cannot_read_crm_or_change_access(crm):
    header = signed(12, "vipperson")
    assert (await crm.client.get("/crm/api/dashboard", headers=header)).status_code == 403
    result = await crm.client.put("/crm/api/vip", headers=header, json={"names": ["newadmin"]})
    assert result.status_code == 403
    assert (
        await crm.client.put(
            "/crm/api/integrations/meta",
            headers=header,
            json={"config": {"ad_account_id": "123456"}, "enabled": True},
        )
    ).status_code == 403



async def test_owner_can_read_crm_dashboard(crm):
    assert (await crm.client.get("/crm/api/dashboard", headers=signed(42))).status_code == 200

async def test_dashboard_separates_vip_stars_cash_and_unclassified(crm):
    await seed(crm)
    result = (await crm.client.get("/crm/api/dashboard", headers=signed())).json()
    assert result["orders"] == 7
    assert result["revenue_uah"] == "300.00"
    assert result["revenue_stars"] == 15
    assert result["vip_orders"] == 2
    assert result["unclassified_orders"] == 1
    assert result["paid_orders"] == 3
    assert result["customers"] == 3
    assert result["balance_uah"] == "270.00"
    assert result["expenses"] == {"UAH": "30.00", "USD": "99.00"}


async def test_order_filter_search_and_customers_without_registration(crm):
    await seed(crm)
    result = (
        await crm.client.get("/crm/api/orders?product=gift&payment=vip", headers=signed())
    ).json()
    assert len(result["items"]) == 1 and result["items"][0]["telegram_id"] == 88
    result = (await crm.client.get("/crm/api/customers?search=77", headers=signed())).json()
    assert result["total"] == 1 and result["items"][0]["id"] is None
    assert (
        await crm.client.put(
            "/crm/api/customers/77/note", headers=signed(), json={"note": "<script>unsafe</script>"}
        )
    ).status_code == 200
    result = (await crm.client.get("/crm/api/customers?search=77", headers=signed())).json()
    assert result["items"][0]["note"] == "<script>unsafe</script>"


async def test_expense_idempotency_and_void(crm):
    payload = {
        "amount": "12.50",
        "currency": "UAH",
        "category": "api",
        "description": "Generation",
        "occurred_on": str(datetime.now(UTC).date()),
        "request_id": str(uuid.uuid4()),
    }
    first = await crm.client.post("/crm/api/expenses", headers=signed(), json=payload)
    second = await crm.client.post("/crm/api/expenses", headers=signed(), json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert (
        await crm.client.post(
            "/crm/api/expenses", headers=signed(), json={**payload, "amount": "99"}
        )
    ).status_code == 409
    async with crm.factory() as session:
        assert await session.scalar(select(func.count(Expense.id))) == 1
    assert (
        await crm.client.post(
            "/crm/api/expenses/" + first.json()["id"] + "/void",
            headers=signed(),
            json={"reason": "Duplicate record"},
        )
    ).status_code == 200
    stats = (await crm.client.get("/crm/api/dashboard", headers=signed())).json()
    assert stats["expenses"] == {}
    async with crm.factory() as session:
        assert (await session.get(Expense, first.json()["id"])).voided
        actions = (await session.execute(select(Audit.action))).scalars().all()
        assert actions == ["expense.create", "expense.void"]


@pytest.mark.parametrize("amount", ["-1", "0", "NaN", "12.123"])
async def test_invalid_expense_rejected(crm, amount):
    payload = {
        "amount": amount,
        "currency": "UAH",
        "category": "api",
        "description": "Generation",
        "occurred_on": str(datetime.now(UTC).date()),
        "request_id": str(uuid.uuid4()),
    }
    assert (
        await crm.client.post("/crm/api/expenses", headers=signed(), json=payload)
    ).status_code == 422


async def test_settings_live_and_retained_on_restart(crm):
    response = await crm.client.patch(
        "/crm/api/settings",
        headers=signed(),
        json={"values": {"gift_price_stars": "77", "menu_price_uah": "450.50"}},
    )
    assert response.status_code == 200
    assert crm.settings.gift_price_stars == 77
    crm.settings.gift_price_stars = 0
    await service.load_runtime_settings(crm.factory)
    assert crm.settings.gift_price_stars == 77
    assert (
        await crm.client.patch(
            "/crm/api/settings", headers=signed(), json={"values": {"gift_price_stars": "1.1"}}
        )
    ).status_code == 422
    assert (
        await crm.client.patch(
            "/crm/api/settings", headers=signed(), json={"values": {"bot_token": "steal"}}
        )
    ).status_code == 422


async def test_credentials_encrypted_retained_and_never_returned(crm):
    payload = {
        "enabled": True,
        "config": {"ad_account_id": "act_123456"},
        "credentials": {"access_token": "secret-token-for-test"},
    }
    response = await crm.client.put("/crm/api/integrations/meta", headers=signed(), json=payload)
    assert response.status_code == 200
    assert "secret-token-for-test" not in response.text
    async with crm.factory() as session:
        row = await session.get(Integration, "meta")
        assert "secret-token-for-test" not in row.encrypted_secrets
        assert (
            security.decrypt_credentials(row.encrypted_secrets)["access_token"]
            == "secret-token-for-test"
        )
    assert (
        await crm.client.put(
            "/crm/api/integrations/meta", headers=signed(), json={**payload, "credentials": {}}
        )
    ).status_code == 200
    async with crm.factory() as session:
        row = await session.get(Integration, "meta")
        assert (
            security.decrypt_credentials(row.encrypted_secrets)["access_token"]
            == "secret-token-for-test"
        )
        log = (await session.execute(select(Audit))).scalars().all()
        assert "secret-token-for-test" not in json.dumps([row.details for row in log])


async def test_sync_never_fabricates_connected_status(crm, monkeypatch):
    await crm.client.put(
        "/crm/api/integrations/meta",
        headers=signed(),
        json={"enabled": True, "config": {"ad_account_id": "123456"}},
    )

    async def fail(*args):
        raise integrations.ProviderError("Meta: HTTP 403. Check permissions.")

    monkeypatch.setattr(integrations, "fetch_report", fail)
    response = await crm.client.post("/crm/api/integrations/meta/sync", headers=signed(), json={})
    assert response.json()["status"] == "error" and response.json()["report"] is None
    monkeypatch.setattr(
        integrations,
        "fetch_report",
        AsyncMock(return_value={"account": "Test", "campaigns": [], "currency": "UAH"}),
    )
    response = await crm.client.post("/crm/api/integrations/meta/sync", headers=signed(), json={})
    assert response.json()["status"] == "connected"


async def test_web_login_and_csrf(crm):
    login = await crm.client.post(
        "/admin/login", data={"username": "owner", "password": "password-for-test"}
    )
    assert login.status_code in (302, 303)
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 200
    session = (await crm.client.get("/crm/api/session")).json()
    assert (
        await crm.client.patch("/crm/api/settings", json={"values": {"gift_price_stars": 10}})
    ).status_code == 403
    assert (
        await crm.client.patch(
            "/crm/api/settings",
            headers={"x-csrf-token": session["csrf"]},
            json={"values": {"gift_price_stars": 10}},
        )
    ).status_code == 200
    await crm.client.get("/admin/logout")
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 401


async def test_telegram_owner_auto_login_survives_reload_and_stale_initdata(crm):
    result = await crm.client.get("/crm/api/session", headers=signed(42))
    assert result.status_code == 200
    assert result.json()["owner"] is True
    csrf = result.json()["csrf"]

    # No Authorization header required after one verified Telegram launch.
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 200
    assert (await crm.client.get(
        "/crm/api/session", headers={"Authorization": "tma invalid"}
    )).status_code == 200

    # A remembered cookie must never bypass CSRF on writes.
    assert (await crm.client.patch(
        "/crm/api/settings", json={"values": {"gift_price_stars": 4}}
    )).status_code == 403
    assert (await crm.client.patch(
        "/crm/api/settings", headers={"x-csrf-token": csrf},
        json={"values": {"gift_price_stars": 4}}
    )).status_code == 200


async def test_vip_telegram_login_is_read_only_and_revocable(crm):
    crm.settings.crm_vip_telegram_ids = (12,)
    response = await crm.client.get(
        "/crm/api/session", headers=signed(12, "VipPerson")
    )
    assert response.status_code == 200
    assert response.json()["owner"] is False
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 200

    # VIP cannot see customer PII, individual orders, exports or secrets.
    for path in (
        "/crm/api/customers", "/crm/api/orders",
        "/crm/api/export/customers", "/crm/api/settings",
        "/crm/api/ledger", "/crm/api/integrations",
    ):
        assert (await crm.client.get(path)).status_code == 403
    assert (await crm.client.put(
        "/crm/api/vip", headers={"x-csrf-token": response.json()["csrf"]},
        json={"names": ["bad"]}
    )).status_code == 403

    # Revocation applies to an existing cookie, not just new launches.
    crm.settings.crm_vip_telegram_ids = ()
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 401


async def test_expired_telegram_cookie_requires_fresh_verified_launch(crm, monkeypatch):
    response = await crm.client.get("/crm/api/session", headers=signed(42))
    assert response.status_code == 200
    actual_time = time.time()
    monkeypatch.setattr(
        security.time, "time",
        lambda: actual_time + security.CRM_TELEGRAM_SESSION_SECONDS + 10,
    )
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 401


async def test_username_vip_cannot_auto_login_without_numeric_allowlist(crm):
    response = await crm.client.get(
        "/crm/api/session", headers=signed(12, "VipPerson")
    )
    assert response.status_code == 403
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 401


async def test_browser_session_overrides_stale_telegram_initdata(crm):
    login = await crm.client.post(
        "/admin/login", data={"username": "owner", "password": "password-for-test"}
    )
    assert login.status_code in (302, 303)
    stale_header = {"Authorization": "tma invalid-signature"}
    result = await crm.client.get("/crm/api/session", headers=stale_header)
    assert result.status_code == 200
    assert result.json()["owner"] is True

    csrf = result.json()["csrf"]
    result = await crm.client.patch(
        "/crm/api/settings",
        headers={**stale_header, "x-csrf-token": csrf},
        json={"values": {"gift_price_stars": 15}},
    )
    assert result.status_code == 200
    await crm.client.get("/admin/logout")
    assert (await crm.client.get("/crm/api/session", headers=stale_header)).status_code == 401


async def test_service_instance_registry_can_be_initialized_idempotently(tmp_path):
    from sqlalchemy import inspect

    from src.orchestrator.models import ServiceInstance

    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "service.db"))
    async with engine.begin() as connection:
        for _ in range(2):
            await connection.run_sync(
                lambda sync_connection: ServiceInstance.__table__.create(
                    sync_connection, checkfirst=True
                )
            )
        names = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_table_names()
        )
        assert "service_instances" in names
    await engine.dispose()


async def test_billing_sqladmin_tables_can_be_initialized_idempotently(tmp_path):
    from sqlalchemy import inspect

    from src.billing.models import Account, Transaction

    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "billing.db"))
    async with engine.begin() as connection:
        for _ in range(2):
            for model in (Account, Transaction):
                await connection.run_sync(
                    lambda sync_connection, table=model.__table__: table.create(
                        sync_connection, checkfirst=True
                    )
                )
        tables = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_table_names()
        )
        assert "accounts" in tables
        assert "transactions" in tables
    await engine.dispose()


async def test_export_has_bom_and_formula_protection(crm):
    await seed(crm)
    async with crm.factory() as session:
        row = await session.get(Customer, 1)
        row.name = '=HYPERLINK("https://evil")'
        await session.commit()
    response = await crm.client.get("/crm/api/export/customers", headers=signed())
    assert response.status_code == 200
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert "'=HYPERLINK" in response.text
    assert response.headers["cache-control"] == "private, no-store"


async def test_shell_does_not_include_private_data_and_assets_are_uncached(crm):
    response = await crm.client.get("/crm")
    assert response.status_code == 200 and "telegram-web-app.js" in response.text
    assert "+380000" not in response.text
    assert (await crm.client.get("/crm/static/private.txt")).status_code == 404
    assert (await crm.client.get("/crm/static/crm.js")).headers[
        "cache-control"
    ] == "private, no-store"


async def test_ledger_missing_is_reported(crm):
    result = (await crm.client.get("/crm/api/ledger", headers=signed())).json()
    assert result["available"] is False


def test_crm_url_is_derived_from_public_origin():
    assert (
        crm_url(Settings(_env_file=None, miniapp_url="https://example.org/miniapp?x=1"))
        == "https://example.org/crm"
    )
    assert not crm_url(Settings(_env_file=None, miniapp_url="http://localhost/miniapp"))


async def test_adapters_pagination_micro_units_and_no_meta_double_count():
    seen = []

    def handle(request):
        seen.append(request)
        if request.url.host == "graph.facebook.com":
            assert "secret" not in str(request.url)
            assert request.headers["authorization"] == "Bearer secret"
            if request.url.path.endswith("insights"):
                rows = [
                    {
                        "campaign_id": "1",
                        "campaign_name": "Campaign",
                        "spend": "12.50",
                        "impressions": "100",
                        "clicks": "10",
                        "actions": [
                            {"action_type": "omni_purchase", "value": "2"},
                            {"action_type": "offsite_conversion.fb_pixel_purchase", "value": "2"},
                        ],
                    }
                ]
                return httpx.Response(
                    200,
                    json={
                        "data": rows,
                        "paging": {"cursors": {"after": "more"}, "next": "https://bad.example"}
                        if "after" not in request.url.params
                        else {},
                    },
                )
            return httpx.Response(200, json={"name": "Meta Test", "currency": "UAH"})
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "google-access"})
        body = json.loads(request.content)
        if "FROM customer" in body["query"]:
            return httpx.Response(
                200,
                json=[
                    {
                        "results": [
                            {"customer": {"descriptiveName": "Google Test", "currencyCode": "USD"}}
                        ]
                    }
                ],
            )
        assert request.headers["authorization"] == "Bearer google-access"
        return httpx.Response(
            200,
            json=[
                {
                    "results": [
                        {
                            "campaign": {"id": "2", "name": "Search"},
                            "metrics": {
                                "costMicros": "1250000",
                                "impressions": "100",
                                "clicks": "5",
                                "conversions": 1,
                            },
                        }
                    ]
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        meta = await integrations.fetch_meta(
            client,
            {"api_version": "v24.0", "ad_account_id": "1234"},
            {"access_token": "secret"},
            30,
        )
        assert len(meta["campaigns"]) == 2 and meta["campaigns"][0]["conversions"] == "2"
        google = await integrations.fetch_google(
            client,
            {"client_id": "oauth", "api_version": "v25", "customer_id": "1234567890"},
            {"client_secret": "secret", "refresh_token": "refresh"},
            30,
        )
        assert google["campaigns"][0]["spend"] == "1.25"
        assert all(request.url.host != "bad.example" for request in seen)


async def test_free_generated_gift_is_recorded_for_crm(crm, monkeypatch, tmp_path):
    mobile, desktop = tmp_path / "mobile.png", tmp_path / "desktop.png"
    job = {
        "id": "a" * 32,
        "free": True,
        "status": "generating",
        "goals": ["one"] * 5,
        "language": "ru",
        "style": "dark",
    }
    monkeypatch.setattr(api, "_read_job", lambda *args: job)
    monkeypatch.setattr(api, "_write_job", lambda *args: None)
    monkeypatch.setattr(
        api,
        "GoalScenePlanner",
        lambda settings: SimpleNamespace(
            plan=AsyncMock(return_value=SimpleNamespace(assignments=[], scenes=[]))
        ),
    )
    monkeypatch.setattr(
        api,
        "ReplicateVisionBoardRenderer",
        lambda **kwargs: SimpleNamespace(
            generate_goal_story=AsyncMock(return_value={"mobile": mobile, "desktop": desktop})
        ),
    )
    monkeypatch.setattr(api, "_validate_gift_files", lambda *args: None)
    monkeypatch.setattr(api, "make_preview", lambda *args: None)
    monkeypatch.setattr(api, "asyncio", SimpleNamespace(to_thread=AsyncMock()))
    await api._generate_gift(88, "a" * 32, [], None)
    async with crm.factory() as session:
        row = await session.get(WallpaperOrder, job["order_id"])
        assert row.paid and row.payment_system == "vip_bypass" and row.amount == Decimal(0)
    assert job["status"] == "ready"


async def test_empty_web_password_does_not_enable_default_login(crm):
    crm.settings.admin_password = SecretStr("")
    response = await crm.client.post(
        "/admin/login", data={"username": "admin", "password": "admin"}
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_secure_telegram_crm_link_authenticates_without_initdata(crm):
    # Only the bot can issue a ticket for an allowlisted numeric Telegram ID.
    url = await login_tickets.issue_crm_login_url(crm.factory, 42)
    assert url is not None and "/crm/entry/" in url
    assert await login_tickets.issue_crm_login_url(crm.factory, 12) is None
    path = "/" + url.split("/", 3)[3]

    # Preview GETs on a separate session cannot spend a fresh ticket or log in.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="http://test", trust_env=False,
    ) as preview:
        for _ in range(2):
            page = await preview.get(path, follow_redirects=False)
            assert page.status_code == 200
            assert '<form method="post">' in page.text
            assert "Войти в Mini CRM" in page.text
            assert url.rsplit("/", 1)[1] not in page.text
            assert page.headers["referrer-policy"] == "no-referrer"
            assert "set-cookie" not in page.headers
        assert (await preview.get("/crm/api/session")).status_code == 401

    entry = await crm.client.post(path, follow_redirects=False)
    assert entry.status_code == 303
    assert entry.headers["location"] == "/crm"
    assert entry.headers["referrer-policy"] == "no-referrer"
    assert (await crm.client.get("/crm/api/session")).json()["owner"] is True
    assert (await crm.client.get("/crm/api/customers")).status_code == 200

    # The same ticket cannot authorize a different browser session.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="http://test", trust_env=False,
    ) as fresh:
        assert (await fresh.post(path, follow_redirects=False)).status_code == 401
        assert (await fresh.get("/crm/api/session")).status_code == 401


@pytest.mark.asyncio
async def test_secure_telegram_crm_ticket_vip_scope_and_revocation(crm):
    crm.settings.crm_vip_telegram_ids = (12,)
    url = await login_tickets.issue_crm_login_url(crm.factory, 12)
    assert url is not None
    assert (await crm.client.post("/" + url.split("/", 3)[3], follow_redirects=False)).status_code == 303
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 200
    assert (await crm.client.get("/crm/api/customers")).status_code == 403
    crm.settings.crm_vip_telegram_ids = ()
    assert (await crm.client.get("/crm/api/dashboard")).status_code == 401


@pytest.mark.asyncio
async def test_secure_telegram_crm_ticket_expiration(crm, monkeypatch):
    url = await login_tickets.issue_crm_login_url(crm.factory, 42)
    assert url is not None
    from datetime import timedelta

    from sqlalchemy import update

    from app.crm.models import CRMLoginTicket
    async with crm.factory() as session:
        await session.execute(
            update(CRMLoginTicket).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()
    response = await crm.client.post("/" + url.split("/", 3)[3], follow_redirects=False)
    assert response.status_code == 401
    assert "Ссылка устарела" in response.text


@pytest.mark.asyncio
async def test_legacy_cleanup_checks_owner_preview_and_existing_orders(crm, tmp_path):
    import os

    from app.crm import legacy_menu_cleanup

    await seed(crm)
    crm.settings.storage_root = tmp_path
    for index in (1, 143):
        file = tmp_path / f"generated/{index}/food_porn_menu_{index}_A3_print.pdf"
        file.parent.mkdir(parents=True)
        file.write_bytes(b"legacy")
        old = legacy_menu_cleanup.CUTOFF.timestamp() - 10
        os.utime(file, (old, old))
    url = "/crm/api/storage/legacy-menu-cleanup"
    assert (await crm.client.get(url)).status_code == 401
    assert (await crm.client.get(url, headers=signed(10))).status_code == 403
    resp = await crm.client.get(url, headers=signed())
    assert resp.status_code == 200
    payload = {"manifest": resp.json()["manifest"], "confirmation": "УДАЛИТЬ СТАРЫЕ ФАЙЛЫ"}
    assert resp.json()["total_files"] == 1
    assert (await crm.client.post(url, headers=signed(10), json=payload)).status_code == 403
    assert (await crm.client.post(url, headers=signed(), json={**payload, "manifest": "1"*64})).status_code == 409
    result = await crm.client.post(url, headers=signed(), json=payload)
    assert result.json() == {"deleted": 1, "bytes": 6, "skipped": 0}
    assert (tmp_path / "generated/1/food_porn_menu_1_A3_print.pdf").exists()
    assert not (tmp_path / "generated/143/food_porn_menu_143_A3_print.pdf").exists()
    async with crm.factory() as session:
        assert (await session.get(Menu, 1)).is_paid
        assert await session.scalar(select(Audit).where(Audit.action == "storage.menu.legacy_cleanup"))


@pytest.mark.asyncio
async def test_local_storage_files_are_owner_only(crm, tmp_path):
    crm.settings.storage_root = tmp_path / "volume"
    path = crm.settings.storage_root / "generated" / "144" / "menu.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"test PDF")
    endpoint = "/crm/api/storage/local"
    assert (await crm.client.get(endpoint)).status_code == 401
    assert (await crm.client.get(endpoint, headers=signed(51, username="VipPerson"))).status_code == 403
    response = await crm.client.get(endpoint + "?search=144&category=menu", headers=signed())
    assert response.status_code == 200
    assert response.json()["items"][0]["path"] == "generated/144/menu.pdf"
    assert "test PDF" not in response.text
    assert str(tmp_path) not in response.text
    assert (await crm.client.get(endpoint + "?category=../", headers=signed())).status_code == 422


@pytest.mark.asyncio
async def test_archive_read_owner_and_paid_customer_without_local_pdf(crm, tmp_path, monkeypatch):
    from io import BytesIO

    from aiogram.types import Chat, Message

    from app.bot.handlers import menu as menu_handler
    from app.crm import menu_archive, storage_artifacts

    await seed(crm)
    crm.settings.storage_root = tmp_path
    raw = b"%PDF-1.6\n" + b"x" * 1200
    name = "food_porn_menu_1_A3_print.pdf"
    path = tmp_path / "generated" / "1" / name
    key = f"food-porn/menu/v1/1/{hashlib.sha256(raw).hexdigest()}/{name}"
    async with crm.engine.begin() as connection:
        await connection.run_sync(storage_artifacts.metadata.create_all)
    async with crm.factory() as session:
        session.add(GeneratedFile(menu_id=1, kind=FileKind.PRINT_PDF, path=str(path)))
        await session.commit()
        now = datetime.now(UTC)
        await session.execute(storage_artifacts.artifacts.insert().values(
            id=1, bot_id="food_porn", connection=menu_archive.CONNECTION,
            bucket=menu_archive.BUCKET, object_key=key, order_type="menu", order_id="1",
            kind="print_pdf", bytes=len(raw), etag="test",
            state="protected", retention_hold=True, registered_at=now, updated_at=now,
        ))
        await session.commit()

    class Body(BytesIO):
        def iter_chunks(self, chunk_size):
            while chunk := self.read(chunk_size):
                yield chunk

    class Store:
        calls = 0
        corrupt = False

        def get_object(self, Bucket, Key):
            assert Bucket == menu_archive.BUCKET and Key == key
            self.calls += 1
            data = raw[:-1] + b"?" if self.corrupt else raw
            return {"Body": Body(data), "ContentLength": len(data), "ETag": '"test"'}

    remote = Store()
    monkeypatch.setattr(menu_archive, "_client", lambda: remote)
    monkeypatch.setattr(menu_archive, "configured", lambda: True)
    monkeypatch.setattr(menu_handler, "get_settings", lambda: crm.settings)
    admin_path = "/crm/api/orders/menu/1/archive/pdf"
    web_path = "/miniapp/api/menus/1/files/pdf"
    assert (await crm.client.get(admin_path)).status_code == 401
    assert (await crm.client.get(admin_path, headers=signed(10))).status_code == 403
    assert (await crm.client.get(web_path, headers=signed(19))).status_code == 404
    assert remote.calls == 0
    for url, uid in ((admin_path, 42), (web_path, 10)):
        result = await crm.client.get(url, headers=signed(uid))
        assert result.status_code == 200 and result.content == raw
        assert result.headers["Cache-Control"] == "private, no-store"
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=10),
        message=Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=10, type="private")),
        answer=AsyncMock(), bot=SimpleNamespace(send_document=AsyncMock()),
    )
    await menu_handler.open_order_material(
        callback, menu_handler.MenuAction(action="download_menu", menu_id=1), crm.factory,
    )
    assert callback.bot.send_document.await_args.kwargs["document"].data == raw
    assert callback.bot.send_document.await_args.kwargs["chat_id"] == 10
    assert not path.exists()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"%PDF-1.6\nlocal original")
    result = await crm.client.get(admin_path, headers=signed())
    assert result.content == raw
    assert path.read_bytes().endswith(b"local original")
    remote.corrupt = True
    result = await crm.client.get(admin_path, headers=signed())
    assert result.status_code == 503
    assert b"%PDF-" not in result.content


@pytest.mark.asyncio
async def test_local_print_delete_protects_completed_menu_without_verified_archive(crm, tmp_path):
    await seed(crm)
    crm.settings.storage_root = tmp_path / "volume"
    for identifier in (1, 4):
        old = crm.settings.storage_root / f"generated/{identifier}/food_porn_menu_{identifier}_A3_print.pdf"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"test PDF")
    exact = "generated/1/food_porn_menu_1_A3_print.pdf"
    pdf = crm.settings.storage_root / exact
    recipe = pdf.with_name("recipes.pdf")
    recipe.write_bytes(b"recipe")
    endpoint = "/crm/api/storage/local"
    inventory = (await crm.client.get(endpoint, headers=signed())).json()
    assert inventory["archive"] == {"status": "restore_unverified", "verified_files": 0}
    rows = {row["path"]: row for row in inventory["items"]}
    assert rows[exact]["archive_status"] == "restore_unverified"
    assert rows[exact]["delete_revision"] is None
    assert rows["generated/4/food_porn_menu_4_A3_print.pdf"]["delete_revision"] is None
    assert rows["generated/1/recipes.pdf"]["delete_revision"] is None
    direct_rev = router.local_storage.inventory(crm.settings.storage_root, search=exact)["items"][0]["delete_revision"]
    assert direct_rev

    payload = {"path": exact, "revision": direct_rev, "confirmation": "УДАЛИТЬ"}
    url = endpoint + "/delete"
    assert (await crm.client.post(url, json=payload)).status_code == 401
    assert (await crm.client.post(url, json=payload, headers=signed(51, username="VipPerson"))).status_code == 403
    assert (await crm.client.post(url, json={**payload, "confirmation": ""}, headers=signed())).status_code == 422
    assert (await crm.client.post(url, json={**payload, "path": "generated/1/recipes.pdf"},
                                  headers=signed())).status_code == 423
    result = await crm.client.post(url, json=payload, headers=signed())
    assert result.status_code == 423
    assert "из архива не проверено" in result.json()["detail"]
    assert pdf.read_bytes() == b"test PDF"
    assert recipe.read_bytes() == b"recipe"
    async with crm.factory() as session:
        menu = await session.get(Menu, 1)
        assert menu.is_paid and menu.status == MenuStatus.COMPLETED
        rows = list(await session.scalars(select(Audit).where(Audit.action == "storage.local.delete_print")))
        assert rows == []


@pytest.mark.asyncio
async def test_bulk_local_delete_protects_all_unverified_formats(crm, tmp_path):
    await seed(crm)
    crm.settings.storage_root = tmp_path / "volume"
    files = {}
    for number, fmt in enumerate(("A3_print", "A4_home", "mobile"), start=1):
        key = f"generated/{number}/food_porn_menu_{number}_{fmt}.pdf"
        full = crm.settings.storage_root / key
        full.parent.mkdir(parents=True)
        full.write_bytes(b"PDF proof")
        files[number] = (key, full)
    base = "/crm/api/storage/local"
    endpoint = base + "/delete-bulk"
    inventory = await crm.client.get(base, headers=signed())
    assert all(item["archive_status"] == "restore_unverified" and item["delete_revision"] is None
               for item in inventory.json()["items"])
    targets = [{"path": key, "revision": "9" * 64} for key, _ in files.values()]
    payload = {"files": targets, "confirmation": "УДАЛИТЬ"}
    assert (await crm.client.post(endpoint, json=payload)).status_code == 401
    assert (await crm.client.post(endpoint, json=payload, headers=signed(51, username="VipPerson"))).status_code == 403
    assert (await crm.client.post(endpoint, json={**payload, "confirmation": ""}, headers=signed())).status_code == 422
    assert (await crm.client.post(endpoint, json={**payload, "files": [targets[0]] * 31},
                                  headers=signed())).status_code == 422
    assert (await crm.client.post(endpoint, json={**payload, "files": [targets[0]] * 2},
                                  headers=signed())).status_code == 422
    rejected = [targets[0], {"path": "uploads/1/photo.jpg", "revision": "9" * 64}]
    assert (await crm.client.post(endpoint, json={**payload, "files": rejected}, headers=signed())).status_code == 423

    response = await crm.client.post(endpoint, json=payload, headers=signed())
    assert response.status_code == 200
    result = response.json()
    assert result["deleted"] == 0 and result["reclaimed_bytes"] == 0
    assert [row["path"] for row in result["skipped"]] == [key for key, _ in files.values()]
    assert all(full.read_bytes() == b"PDF proof" for _, full in files.values())


async def menu_order_assets(crm, tmp_path, number, *, outside=False):
    crm.settings.storage_root = tmp_path / "volume"
    root = tmp_path / "outside" if outside else crm.settings.generated_dir / str(number)
    root.mkdir(parents=True)
    names = ("menu.pdf", "recipes.pdf")
    async with crm.factory() as session:
        for file_kind, name in zip((FileKind.PRINT_PDF, FileKind.RECIPE_SHEET), names, strict=True):
            file = root / name
            file.write_bytes(b"%PDF-" + b"X" * 1024)
            session.add(GeneratedFile(menu_id=number, kind=file_kind, path=str(file)))
        await session.commit()


@pytest.mark.asyncio
async def test_crm_menu_resend_only_verified_existing_files(crm, tmp_path, monkeypatch):
    await seed(crm)
    await menu_order_assets(crm, tmp_path, 1)
    bot = SimpleNamespace(send_media_group=AsyncMock(return_value=[]))
    pipeline = SimpleNamespace(retry=AsyncMock(return_value=True))
    monkeypatch.setattr(main.app.state, "bot", bot, raising=False)
    monkeypatch.setattr(main.app.state, "pipeline", pipeline, raising=False)
    route = "/crm/api/orders/menu/1"
    data = {"action": "resend", "confirmation": "ОТПРАВИТЬ"}
    vip = signed(51, username="VipPerson")
    assert (await crm.client.get(route)).status_code == 401
    assert (await crm.client.get(route, headers=vip)).status_code == 403
    assert (await crm.client.post(route+"/action", headers=vip, json=data)).status_code == 403
    assert (await crm.client.get("/crm/api/orders/menu/999", headers=signed())).status_code == 404
    details = (await crm.client.get(route, headers=signed())).json()
    assert details["payment"]["kind"] == "cash"
    assert details["production"]["status"] == "completed"
    assert details["delivery"]["status"] == "unverified"
    assert details["actions"] == {"resend": True, "retry": False}
    assert "storage_root" not in str(details) and str(tmp_path) not in str(details)
    blocked = await crm.client.post(route+"/action", headers=signed(), json={**data, "chat_id": 42})
    assert blocked.status_code == 422
    assert (await crm.client.post(route+"/action", headers=signed(), json={
        **data, "confirmation": "ПОВТОРИТЬ",
    })).status_code == 422
    assert bot.send_media_group.await_count == 0

    result = await crm.client.post(route+"/action", headers=signed(), json=data)
    assert result.status_code == 200 and result.json()["result"] == "sent"
    sent = bot.send_media_group.await_args.kwargs
    assert sent["chat_id"] == 10 and len(sent["media"]) == 2
    assert [document.media.path.name for document in sent["media"]] == ["menu.pdf", "recipes.pdf"]
    assert (await crm.client.post(route+"/action", headers=signed(), json=data)).status_code == 409
    bot.send_media_group.assert_awaited_once()
    pipeline.retry.assert_not_awaited()
    details = (await crm.client.get(route, headers=signed())).json()
    assert details["delivery"]["status"] == "sent"
    assert details["delivery"]["confirmed_at"]


@pytest.mark.asyncio
async def test_crm_menu_resend_rejects_files_outside_order_storage(crm, tmp_path, monkeypatch):
    await seed(crm)
    await menu_order_assets(crm, tmp_path, 1, outside=True)
    bot = SimpleNamespace(send_media_group=AsyncMock())
    monkeypatch.setattr(main.app.state, "bot", bot, raising=False)
    response = await crm.client.post("/crm/api/orders/menu/1/action", headers=signed(),
                                     json={"action": "resend", "confirmation": "ОТПРАВИТЬ"})
    assert response.status_code == 409
    bot.send_media_group.assert_not_awaited()


@pytest.mark.asyncio
async def test_crm_menu_retry_keeps_order_and_rejects_active_leases(crm, monkeypatch):
    await seed(crm)
    async with crm.factory() as session:
        menu = await session.get(Menu, 4)
        menu.status = MenuStatus.FAILED
        menu.cover_photo_path = "/not-accessed/cover.jpg"
        menu.spread_photo_path = "/not-accessed/spread.jpg"
        menu.processing_lease_until = datetime.now(UTC) + router.menu_operations.ACTION_COOLDOWN
        session.add(MenuItem(menu_id=4, generation_status=GenerationStatus.PENDING,
                             category=ItemCategory.MAIN, position=1, title="Блюдо"))
        await session.commit()

    pipeline = SimpleNamespace(retry=AsyncMock(return_value=True))
    bot = SimpleNamespace(send_media_group=AsyncMock())
    monkeypatch.setattr(main.app.state, "bot", bot, raising=False)
    monkeypatch.setattr(main.app.state, "pipeline", pipeline, raising=False)
    route = "/crm/api/orders/menu/4"
    payload = {"action": "retry", "confirmation": "ПОВТОРИТЬ"}
    assert (await crm.client.post(route+"/action", headers=signed(), json=payload)).status_code == 409
    pipeline.retry.assert_not_awaited()
    async with crm.factory() as session:
        menu = await session.get(Menu, 4)
        menu.processing_lease_until = None
        await session.commit()
    details = (await crm.client.get(route, headers=signed())).json()
    assert details["production"]["stage"] == "images"
    assert details["actions"] == {"retry": True, "resend": False}
    response = await crm.client.post(route+"/action", headers=signed(), json=payload)
    assert response.json() == {"result": "queued"}
    pipeline.retry.assert_awaited_once_with(4, 10, pending_only=True)
    assert (await crm.client.post(route+"/action", headers=signed(), json=payload)).status_code == 409
    assert pipeline.retry.await_count == 1
    bot.send_media_group.assert_not_awaited()
    async with crm.factory() as session:
        menu = await session.get(Menu, 4)
        assert not menu.is_paid and menu.payment_id is None and menu.status == MenuStatus.QUEUED


@pytest.mark.asyncio
async def test_crm_menu_resend_never_duplicates_pending_wayforpay_delivery(crm, tmp_path, monkeypatch):
    await seed(crm)
    await menu_order_assets(crm, tmp_path, 1)
    bot = SimpleNamespace(send_media_group=AsyncMock())
    monkeypatch.setattr(main.app.state, "bot", bot, raising=False)
    async with crm.factory() as session:
        menu = await session.get(Menu, 1)
        menu.payment_system, menu.payment_id, menu.status = "wayforpay", "menu-1", MenuStatus.PAID
        session.add(WayForPayPayment(
            telegram_user_id=10, product="menu", reference_id="1", order_reference=menu.payment_id,
            checkout_token="sample", amount=Decimal("100"), currency="UAH", description="synthetic set",
            status="approved", test_mode=False, grants_entitlement=True, delivery_due_at=datetime.now(UTC),
        ))
        await session.commit()
    route = "/crm/api/orders/menu/1"
    details = (await crm.client.get(route, headers=signed())).json()
    assert details["delivery"]["status"] == "scheduled"
    assert details["actions"]["resend"] is False
    response = await crm.client.post(route+"/action", headers=signed(),
                                     json={"action": "resend", "confirmation": "ОТПРАВИТЬ"})
    assert response.status_code == 409
    bot.send_media_group.assert_not_awaited()


@pytest.mark.asyncio
async def test_crm_menu_timeout_requires_telegram_check_and_no_automatic_resend(crm, tmp_path, monkeypatch):
    await seed(crm)
    await menu_order_assets(crm, tmp_path, 1)
    bot = SimpleNamespace(send_media_group=AsyncMock(side_effect=TimeoutError))
    monkeypatch.setattr(main.app.state, "bot", bot, raising=False)
    route = "/crm/api/orders/menu/1"
    payload = {"action": "resend", "confirmation": "ОТПРАВИТЬ"}
    response = await crm.client.post(route+"/action", headers=signed(), json=payload)
    assert response.status_code == 502
    details = (await crm.client.get(route, headers=signed())).json()
    assert details["delivery"]["status"] == "check_telegram"
    assert details["delivery"]["confirmed_at"] is None
    assert details["actions"]["resend"] is False
    assert (await crm.client.post(route+"/action", headers=signed(), json=payload)).status_code == 409
    bot.send_media_group.assert_awaited_once()


@pytest.mark.asyncio
async def test_system_tab_is_owner_only_and_never_returns_secrets(crm, monkeypatch):
    from sqlalchemy import text

    crm.settings.bot_token = "123:test"
    crm.settings.database_url = "postgresql://login:db-pass-unique@hidden-db.example/db"
    crm.settings.openai_api_key = SecretStr("api-key-unique-value")
    crm.settings.wayforpay_merchant_secret_key = SecretStr("merchant-secret-unique")
    crm.settings.openai_image_model = "gpt-image-1.5"
    crm.settings.recipe_model = "gpt-4o-mini"
    monkeypatch.setenv("RAILWAY_PROJECT_NAME", "Food_Porn")
    monkeypatch.setenv("RAILWAY_SERVICE_NAME", "Food_Porn")
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "1" * 40)
    monkeypatch.setenv("DO_NOT_EXPOSE", "environment-secret-unique")
    async with crm.engine.begin() as conn:
        await conn.execute(text("CREATE TABLE alembic_version (version_num TEXT NOT NULL)"))
        await conn.execute(text("INSERT INTO alembic_version VALUES ('20261214_0038')"))
        await conn.execute(text(
            "INSERT INTO ai_generation_logs "
            "(user_id, model_name, prompt_tokens, completion_tokens, cost_usd, exchange_rate, cost_uah, provider, "
            "operation, cached_input_tokens, status, pricing_source, details, created_at, updated_at) VALUES "
            "(:user, :model, 1, 1, 0, 41, 0, 'openai', 'test', 0, :status, 'estimate', :details, "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ), [
            {"user": 98123123, "model": "gpt-4o-mini", "status": "success", "details": '{"private":"do-not-show"}'},
            {"user": 98123124, "model": "gpt-image-1.5", "status": "failed", "details": "{}"},
        ])
    assert (await crm.client.get("/crm/api/system")).status_code in {401, 403}
    assert (await crm.client.get("/crm/api/system", headers=signed(99, "VipPerson"))).status_code == 403
    response = await crm.client.get("/crm/api/system", headers=signed())
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    snapshot = response.json()
    assert snapshot["ai"]["models"]["menu_images"] == "gpt-image-1.5"
    assert snapshot["railway"]["commit"] == "1" * 12
    assert snapshot["database"]["status"] == "connected"
    assert snapshot["database"]["applied_revisions"] == ["20261214_0038"]
    assert [(x["model"], x["calls"]) for x in snapshot["ai_activity"]] == [("gpt-4o-mini", 1)]
    assert snapshot["service_config"]["openai"] is True
    assert snapshot["storage"]["filesystems"]
    for private in ("db-pass-unique", "hidden-db.example", "api-key-unique-value", "merchant-secret-unique",
                    "environment-secret-unique", "123:test", "98123123", "do-not-show"):
        assert private not in response.text


@pytest.mark.asyncio
async def test_my_orders_uses_owner_and_reopens_only_existing_collages(crm, monkeypatch, tmp_path):
    from zipfile import ZipFile

    from aiogram import Bot, Dispatcher
    from aiogram.methods import AnswerCallbackQuery, CreateInvoiceLink, SendDocument, SendMessage
    from aiogram.types import Update
    from PIL import Image

    from app.bot.states.wallpaper import WallpaperStates

    owner = 71
    settings = crm.settings.model_copy(update={
        "storage_root": tmp_path, "wayforpay_test_mode": False,
        "wayforpay_merchant_account": "fixture-merchant",
        "wayforpay_merchant_secret_key": SecretStr("fixture-only-no-network"),
        "print_poster_width_mm": 30, "print_poster_height_mm": 40, "print_dpi": 72,
    })
    mobile, desktop = (tmp_path / name for name in ("mobile.png", "desktop.png"))
    for path in (mobile, desktop):
        Image.new("RGB", (108, 192), "#6a1d30").save(path)
    async with crm.factory() as session:
        customer = Customer(
            telegram_user_id=owner, phone="+380000071", name="Fixture",
            language=Language.RU, country="Ukraine", city="Kyiv",
        )
        session.add(customer)
        await session.flush()
        session.add(Menu(id=210, customer_id=customer.id, status=MenuStatus.DRAFT))

        def order(order_id, owner_id, *, paid=False, missing=False):
            return WallpaperOrder(
                id=order_id, telegram_user_id=owner_id, paid=paid, amount=Decimal("15.00"), stars_amount=5,
                mobile_path=str(mobile if not missing else tmp_path / "not-found.png"),
                desktop_path=str(desktop),
            )

        session.add_all([
            order(101, owner, paid=True), order(102, owner), order(104, owner, missing=True),
            order(999, owner + 1, paid=True),
            *(order(110 + i, owner) for i in range(8)),
        ])
        session.add(WayForPayPayment(
            telegram_user_id=owner, product="wallpaper", reference_id="102", order_reference="fixture-open",
            checkout_token="fixture-checkout-token", description="Existing checkout", amount=Decimal("36.50"),
            currency="UAH", test_mode=False, grants_entitlement=True, status="pending",
        ))
        await session.commit()

    outbound = []

    async def capture(_bot, method, **kwargs):
        outbound.append(method)
        if isinstance(method, CreateInvoiceLink):
            return "https://example.invalid/fixture-stars"

    monkeypatch.setattr(Bot, "__call__", capture)
    include_routers = Dispatcher.include_routers

    def isolated_include(dispatcher, *routers):
        for child in routers:
            monkeypatch.setattr(child, "_parent_router", None)
        return include_routers(dispatcher, *routers)

    monkeypatch.setattr(Dispatcher, "include_routers", isolated_include)
    bot = Bot("12345:dummy")
    dispatcher = main.create_dispatcher(settings, SimpleNamespace(session_factory=crm.factory), object())
    context = dispatcher.fsm.get_context(bot=bot, chat_id=owner, user_id=owner)
    update_id = 0

    async def press(data, *, actor=owner, chat_type="private"):
        nonlocal update_id
        update_id += 1
        outbound.clear()
        await dispatcher.feed_update(bot, Update.model_validate({
            "update_id": update_id,
            "callback_query": {
                "id": str(update_id), "data": data, "chat_instance": "fixture",
                "from": {"id": actor, "is_bot": False, "first_name": "Synthetic", "language_code": "ru"},
                "message": {"date": 1700000000, "message_id": update_id, "chat": {"id": actor, "type": chat_type}},
            },
        }))

    def buttons():
        return [
            b for m in outbound if isinstance(m, SendMessage) and hasattr(m.reply_markup, "inline_keyboard")
            for row in m.reply_markup.inline_keyboard for b in row
        ]

    def keys():
        return [b.callback_data for b in buttons()]

    try:
        await context.set_state(WallpaperStates.waiting_for_goals)
        await context.set_data({"draft_marker": 123})
        await press("home_orders")
        assert keys() == ["orders_menus", "gift_orders", "back_to_products"]
        await press("orders_menus")
        assert "menu:view:210:" in keys() and "home_orders" in keys()
        await press("gift_orders")
        assert "gift_order:117" in keys() and "gift_order:999" not in keys()
        await press(next(key for key in keys() if key.startswith("gift_orders:")))
        assert {"gift_order:101", "gift_order:102", "gift_order:104"} <= set(keys())
        assert "gift_order:999" not in keys()
        await press("gift_order:101")
        assert "gift_redownload:101" in keys() and "gift_recheckout:101" not in keys()
        await press("gift_redownload:101")
        assert len([m for m in outbound if isinstance(m, SendDocument)]) == 3
        with ZipFile(tmp_path / "print_order_101.zip") as zipfile:
            assert "mobile_original.png" in zipfile.namelist()
        await press("gift_recheckout:101")
        assert len(outbound) == 1 and isinstance(outbound[0], AnswerCallbackQuery)
        assert outbound[0].show_alert and "Уже оплачено" in outbound[0].text
        await press("gift_order:102")
        assert "gift_recheckout:102" in keys() and "gift_redownload:102" not in keys()
        for _ in range(2):
            await press("gift_recheckout:102")
            links = [b for b in buttons() if b.url]
            assert len(links) == 2 and links[0].url.endswith("fixture-checkout-token")
            assert "36.50 UAH" in links[0].text and links[1].url == "https://example.invalid/fixture-stars"
            invoice = next(m for m in outbound if isinstance(m, CreateInvoiceLink))
            assert invoice.payload == "fp:wallpaper:102:71:5"

        # A provider-declined checkout gets a new link at the original amount,
        # while a new order gets a single checkout even when reopened twice.
        async with crm.factory() as session:
            previous = await session.scalar(select(WayForPayPayment).where(
                WayForPayPayment.order_reference == "fixture-open",
            ))
            previous.status = "failed"
            await session.commit()
        await press("gift_recheckout:102")
        replacement = next(b for b in buttons() if b.url)
        assert not replacement.url.endswith("fixture-checkout-token") and "36.50 UAH" in replacement.text
        await press("gift_recheckout:102")
        assert next(b.url for b in buttons() if b.url) == replacement.url
        await press("gift_recheckout:110")
        fresh_url = next(b.url for b in buttons() if b.url)
        await press("gift_recheckout:110")
        assert next(b.url for b in buttons() if b.url) == fresh_url

        for key, actor, chat_type in (
            ("gift_order:999", owner, "private"), ("gift_redownload:101", owner + 1, "private"),
            ("gift_recheckout:102", owner + 1, "private"), ("gift_recheckout:104", owner, "private"),
            ("gift_orders", owner, "group"),
        ):
            await press(key, actor=actor, chat_type=chat_type)
            assert len(outbound) == 1 and isinstance(outbound[0], AnswerCallbackQuery) and outbound[0].show_alert
        assert await context.get_state() == WallpaperStates.waiting_for_goals.state
        assert await context.get_data() == {"draft_marker": 123}
        async with crm.factory() as session:
            assert await session.scalar(select(func.count()).select_from(WallpaperOrder)) == 12
            assert await session.scalar(select(func.count()).select_from(WayForPayPayment)) == 3
    finally:
        await dispatcher.fsm.close()
        await bot.session.close()

@pytest.mark.asyncio
async def test_ad_drafts_are_owner_only_and_setup_never_contacts_ad_provider(crm, monkeypatch):
    from app.crm import ad_drafts
    from app.crm.models import AdDraft, AdStart

    report = AsyncMock(side_effect=AssertionError("Never contact an ad provider for a draft"))
    monkeypatch.setattr(integrations, "fetch_report", report)
    monkeypatch.setattr(ad_drafts, "live_bot_name", AsyncMock(return_value="MenuDishesForLove_bot"))
    endpoint = "/crm/api/ads/drafts"
    data = {"title": " Детское меню · тест ", "product": "kids_menu", "channel": "instagram",
            "audience": "Родители школьников", "budget_uah": "150.50", "note": "Показать Школу магии"}
    assert (await crm.client.get(endpoint)).status_code == 401
    assert (await crm.client.get(endpoint, headers=signed(12, "VipPerson"))).status_code == 403
    assert (await crm.client.post(endpoint, headers=signed(12, "VipPerson"), json=data)).status_code == 403
    assert (await crm.client.post(endpoint, headers=signed(), json={**data, "budget_uah": "-1"})).status_code == 422
    r = await crm.client.post(endpoint, headers=signed(), json=data)
    assert r.status_code == 201, r.text
    draft = r.json()
    assert draft["title"] == "Детское меню · тест" and draft["budget_uah"] == "150.50"
    assert draft["link"] == f"https://t.me/MenuDishesForLove_bot?start=adv_{draft['code']}"
    code = draft["code"]
    async with crm.factory() as s:
        assert await ad_drafts.record_start(s, code, 901234, crm.settings)
        assert not await ad_drafts.record_start(s, code, 901234, crm.settings)
        assert await ad_drafts.record_start(s, code, 901235, crm.settings)
        assert not await ad_drafts.record_start(s, "unknown_link_abcd", 901236, crm.settings)
        recorded = list(await s.scalars(select(AdStart)))
        assert len(recorded) == 2 and all(len(row.visitor_hash) == 64 for row in recorded)
        assert await s.get(AdDraft, code)
    view = await crm.client.get(endpoint, headers=signed())
    assert view.headers["Cache-Control"] == "private, no-store"
    assert view.json()["items"][0]["unique_starts"] == 2
    assert "901234" not in view.text and "visitor_hash" not in view.text
    # Editing notes/plan does not change the link or who the draft attributes.
    patch = {"title": "Новый текст", "budget_uah": "20.00", "note": "Другой ролик"}
    assert (await crm.client.patch(endpoint + "/" + code, headers=signed(), json=patch)).status_code == 200
    assert (await crm.client.patch(endpoint + "/" + code, headers=signed(), json={**patch, "channel": "google"})).status_code == 422
    view = (await crm.client.get(endpoint, headers=signed())).json()["items"][0]
    assert view["link"] == draft["link"] and view["unique_starts"] == 2
    assert view["title"] == "Новый текст" and view["channel"] == draft["channel"]
    assert (await crm.client.post(endpoint + "/" + code + "/archive", headers=signed())).status_code == 200
    async with crm.factory() as s:
        assert not await ad_drafts.record_start(s, code, 901236, crm.settings)
    view = (await crm.client.get(endpoint, headers=signed())).json()["items"][0]
    assert view["archived"] and view["link"] is None and view["unique_starts"] == 2
    assert (await crm.client.patch(endpoint + "/" + code, headers=signed(), json=patch)).status_code == 409
    report.assert_not_awaited()


@pytest.mark.asyncio
async def test_campaign_create_requires_active_matching_campaign_and_existing_start(crm, monkeypatch):
    from app.crm import ad_drafts

    monkeypatch.setattr(ad_drafts, "live_bot_name", AsyncMock(return_value="MenuDishesForLove_bot"))
    endpoint = "/crm/api/ads/drafts"
    codes = []
    for title in ("First", "Second"):
        response = await crm.client.post(endpoint, headers=signed(), json={
            "title": title, "product": "gift", "channel": "instagram",
        })
        assert response.status_code == 201
        codes.append(response.json()["code"])
    first, second = codes
    async with crm.factory() as session:
        for code in codes:
            assert await ad_drafts.record_start(session, code, 91, crm.settings)
        assert not await ad_drafts.record_create_click(session, first, "menu", 91, crm.settings)
        assert not await ad_drafts.record_create_click(session, first, "gift", 92, crm.settings)
        assert await ad_drafts.record_create_click(session, first, "gift", 91, crm.settings)
        assert not await ad_drafts.record_create_click(session, first, "gift", 91, crm.settings)
    assert (await crm.client.post(f"{endpoint}/{second}/archive", headers=signed())).status_code == 200
    async with crm.factory() as session:
        assert not await ad_drafts.record_create_click(session, second, "gift", 91, crm.settings)
    response = await crm.client.get(endpoint, headers=signed())
    rows = {row["code"]: row for row in response.json()["items"]}
    assert rows[first]["unique_create_clicks"] == 1
    assert rows[second]["unique_create_clicks"] == 0
    assert "clicked_create_at" not in response.text and "visitor_hash" not in response.text


@pytest.mark.asyncio
async def test_ad_start_keeps_regular_onboarding_even_when_tracking_fails(crm, monkeypatch):
    message = SimpleNamespace(
        text="/start@MenuDishesForLove_bot adv_abcdefghijklmnop",
        from_user=SimpleNamespace(id=63),
        answer=AsyncMock(),
    )
    state = SimpleNamespace(get_data=AsyncMock(return_value={"pending_food": True}), clear=AsyncMock())
    bad_database = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(start, "record_start", bad_database)
    await start.open_ad_link(message, state)
    assert bad_database.await_args.args[1:3] == ("abcdefghijklmnop", 63)
    state.clear.assert_not_awaited()
    assert "Language" in message.answer.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saved", "archived", "product", "expected", "asset", "action"),
    [
        ("fsm", False, "menu", "Завтрак как в ресторане", "storefront-menu.jpg", "prod_food_porn"),
        ("profile", False, "gift", "Put your dreams", "gift.jpg", "prod_manifestation"),
        ("first_visit", False, "little_legend", "главный герой сказки", None, "prod_little_legend"),
        ("fsm", False, "kids_menu", "Завтрак в Школе магии", "menu-kids-magic.jpg", "prod_food_porn"),
        ("fsm", False, "video", "Ваша история в видео", None, "prod_manifestation"),
        ("fsm", True, "gift", "Завтрак как в ресторане", "storefront-menu.jpg", "prod_food_porn"),
        ("hidden", False, "gift", "Завтрак как в ресторане", "storefront-menu.jpg", "prod_food_porn"),
    ],
)
async def test_campaign_link_via_dispatcher_preserves_draft_and_deduplicates(
    crm, monkeypatch, saved, archived, product, expected, asset, action,
):
    from aiogram import Bot, Dispatcher
    from aiogram.methods import AnswerCallbackQuery, SendMessage, SendPhoto
    from aiogram.types import Update, User

    from app.crm import ad_drafts
    from app.services.settings_service import product_modes

    bot_name = "MenuDishesForLove_bot"
    monkeypatch.setattr(ad_drafts, "live_bot_name", AsyncMock(return_value=bot_name))
    endpoint = "/crm/api/ads/drafts"
    response = await crm.client.post(
        endpoint, headers=signed(),
        json={"title": "Test campaign", "product": product, "channel": "instagram"},
    )
    assert response.status_code == 201
    draft = response.json()
    if archived:
        assert (await crm.client.post(f"{endpoint}/{draft['code']}/archive", headers=signed())).status_code == 200

    visitor = 63
    crm.settings.menu_kids_enabled = True
    monkeypatch.setattr(start, "product_modes", product_modes)
    monkeypatch.setattr(start, "product_available", AsyncMock(return_value=True))
    if saved == "hidden":
        async with crm.factory() as session:
            session.add(AppSetting(key="product_availability_gift", value="off"))
            await session.commit()
    if saved == "profile":
        async with crm.factory() as session:
            session.add(Customer(
                telegram_user_id=visitor, name="Profile", phone="+380000", language=Language.EN,
                country="Ukraine", city="Kyiv",
            ))
            await session.commit()

    bot = Bot("12345:dummy")
    sent = []

    async def capture(self, method, **kwargs):
        sent.append(method)

    monkeypatch.setattr(Bot, "__call__", capture)
    monkeypatch.setattr(Bot, "me", AsyncMock(return_value=User(
        id=12345, is_bot=True, first_name="Test", username=bot_name,
    )))
    # Production attaches module-level routers once. Restore their parent
    # between parametrized dispatchers and between independent tests.
    include_routers = Dispatcher.include_routers

    def isolated_include(dispatcher, *routers):
        for child in routers:
            monkeypatch.setattr(child, "_parent_router", None)
        return include_routers(dispatcher, *routers)

    monkeypatch.setattr(Dispatcher, "include_routers", isolated_include)
    dispatcher = main.create_dispatcher(
        crm.settings, SimpleNamespace(session_factory=crm.factory), object(),
    )
    context = dispatcher.fsm.get_context(bot=bot, chat_id=visitor, user_id=visitor)
    before = {"menu_id": 17, "ui_lang": "ru", "lang_selected": True} if saved in {"fsm", "hidden"} else {}
    pending = "pending_order_step" if saved in {"fsm", "hidden"} else None

    def check_preview(method):
        if asset:
            assert isinstance(method, SendPhoto) and expected in method.caption
            assert method.photo.path.name == asset
        else:
            assert isinstance(method, SendMessage) and expected in method.text
        if not archived and saved != "hidden":
            assert [b.callback_data for row in method.reply_markup.inline_keyboard for b in row] == [
                f"ad_create:{product}:{draft['code']}", "campaign_prices", "campaign_home",
            ]
        else:
            assert method.reply_markup.inline_keyboard[0][0].callback_data == action

    try:
        await context.set_data(before)
        await context.set_state(pending)
        # Telegram supplies /start with the payload from the actual CRM link.
        _, _, payload = draft["link"].partition("?start=")
        for update_id, command in enumerate((f"/start {payload}", f"/start@{bot_name} {payload}"), 1):
            sent.clear()
            await dispatcher.feed_update(bot, Update.model_validate({
                "update_id": update_id,
                "message": {
                    "message_id": update_id, "date": 1700000000,
                    "chat": {"id": visitor, "type": "private"},
                    "from": {"id": visitor, "is_bot": False, "first_name": "Visitor"},
                    "text": command,
                },
            }))
            assert len(sent) == 1
            method = sent[0]
            if saved == "first_visit":
                assert isinstance(method, SendMessage) and "Language" in method.text
                assert method.reply_markup.inline_keyboard[1][0].callback_data == f"ad_lang:ru:{draft['code']}"
            else:
                check_preview(method)
            assert await context.get_state() == pending
            assert await context.get_data() == before
        if saved == "first_visit":
            sent.clear()
            await dispatcher.feed_update(bot, Update.model_validate({
                "update_id": 3,
                "callback_query": {
                    "id": "test-callback", "from": {"id": visitor, "is_bot": False, "first_name": "Visitor"},
                    "chat_instance": "test", "data": f"ad_lang:ru:{draft['code']}",
                    "message": {"message_id": 2, "date": 1700000000, "chat": {"id": visitor, "type": "private"}},
                },
            }))
            assert isinstance(sent[0], AnswerCallbackQuery)
            check_preview(sent[1])
            assert await context.get_data() == {"ui_lang": "ru", "lang_selected": True}
        report = await crm.client.get(endpoint, headers=signed())
        row = next(item for item in report.json()["items"] if item["code"] == draft["code"])
        assert row["unique_starts"] == (0 if archived else 1)
        assert row["approved_orders"] == row["paid_orders"] == 0
        assert row["unique_create_clicks"] == 0
        if saved == "fsm" and product == "menu":
            for update_id in (4, 5):
                sent.clear()
                await dispatcher.feed_update(bot, Update.model_validate({
                    "update_id": update_id,
                    "callback_query": {
                        "id": str(update_id), "from": {"id": visitor, "is_bot": False, "first_name": "Visitor"},
                        "chat_instance": "test", "data": f"ad_create:menu:{draft['code']}",
                        "message": {"message_id": 2, "date": 1700000000, "chat": {"id": visitor, "type": "private"}},
                    },
                }))
                # The existing customer flow still asks for a contact, not a payment.
                assert isinstance(sent[0], SendMessage) and "Поделитесь" in sent[0].text
                assert isinstance(sent[1], AnswerCallbackQuery)
            report = await crm.client.get(endpoint, headers=signed())
            row = next(item for item in report.json()["items"] if item["code"] == draft["code"])
            assert row["unique_starts"] == row["unique_create_clicks"] == 1
            assert row["approved_orders"] == row["paid_orders"] == 0
        async with crm.factory() as session:
            assert await session.scalar(select(func.count()).select_from(Customer)) == (1 if saved == "profile" else 0)
            assert await session.scalar(select(func.count()).select_from(Menu)) == 0
    finally:
        await dispatcher.fsm.close()
        await bot.session.close()


@pytest.mark.asyncio
async def test_gift_campaign_counts_only_one_verified_live_wayforpay_receipt(crm, monkeypatch, tmp_path):
    from app.crm import ad_drafts
    from app.crm.models import AdGiftAttribution, GiftPaymentReceipt
    from app.services.gift_purchases import create_gift_quote
    from app.services.wayforpay import WayForPayService, apply_verified_payment

    endpoint = "/crm/api/ads/drafts"
    monkeypatch.setattr(ad_drafts, "live_bot_name", AsyncMock(return_value="MenuDishesForLove_bot"))
    settings = crm.settings.model_copy(update={
        "wayforpay_test_mode": False, "public_base_url": "https://example.org",
        "wayforpay_merchant_account": "fixture-merchant",
        "wayforpay_merchant_secret_key": SecretStr("fixture-secret-no-network"),
        "wayforpay_wallpaper_price_uah": Decimal("15.00"),
    })
    image = tmp_path / "synthetic.jpg"
    image.write_bytes(b"fictional gift example")
    service = WayForPayService(settings)
    owner = 63

    async def campaign(title, product):
        response = await crm.client.post(endpoint, headers=signed(), json={
            "title": title, "channel": "instagram", "product": product,
        })
        assert response.status_code == 201
        return response.json()["code"]

    async def choose(code, product):
        async with crm.factory() as session:
            await ad_drafts.record_start(session, code, owner, settings)
            await ad_drafts.record_create_click(session, code, product, owner, settings)

    async def quote(suffix):
        return await create_gift_quote(
            crm.factory, settings=settings, user_id=owner, choice="collage",
            goals=[f"goal {i} {suffix}" for i in range(5)], photo_paths=[image], style="dark",
        )

    async def checkout(purchase, provider=service):
        async with crm.factory() as session:
            payment, _ = await provider.create_checkout(
                session, telegram_user_id=owner, product="gift_purchase", reference_id=purchase.id,
                description="Synthetic checkout", amount_override=purchase.total_amount,
            )
        return payment

    async def report():
        response = await crm.client.get(endpoint, headers=signed())
        assert response.status_code == 200
        assert "lookup_hash" not in response.text and "provider_payment_id" not in response.text
        return {r["code"]: (r["approved_orders"], r["paid_orders"]) for r in response.json()["items"]}

    first, later, video = (
        await campaign("First collage", "gift"), await campaign("Another collage", "gift"),
        await campaign("Video", "video"),
    )
    await choose(first, "gift")
    await choose(video, "video")
    purchase = await quote("live")
    attempt = await checkout(purchase)
    assert await report() == {first: (1, 0), later: (0, 0), video: (0, 0)}

    # A newer campaign cannot steal an existing invoice, and test invoices
    # never appear as commercial checkouts.
    await choose(later, "gift")
    assert (await checkout(purchase)).id == attempt.id
    sandbox = await checkout(await quote("sandbox"), WayForPayService(settings.model_copy(update={"wayforpay_test_mode": True})))
    assert sandbox.test_mode is True
    assert await report() == {first: (1, 0), later: (0, 0), video: (0, 0)}

    payload = {
        "merchantAccount": "fixture-merchant", "orderReference": attempt.order_reference,
        "amount": f"{attempt.amount:.2f}", "currency": "UAH", "authCode": "FIXTURE",
        "cardPan": "000000****0000", "transactionStatus": "Approved", "reasonCode": "1100",
    }
    fields = (
        "merchantAccount", "orderReference", "amount", "currency",
        "authCode", "cardPan", "transactionStatus", "reasonCode",
    )
    payload["merchantSignature"] = hmac.new(
        b"fixture-secret-no-network", ";".join(payload[k] for k in fields).encode(), hashlib.md5,
    ).hexdigest()
    assert service.verify_provider_payload(attempt, payload)
    for _ in range(2):
        async with crm.factory() as session:
            saved = await session.get(WayForPayPayment, attempt.id)
            assert await apply_verified_payment(session, saved, payload)
    assert await report() == {first: (1, 1), later: (0, 0), video: (0, 0)}
    async with crm.factory() as session:
        assert await session.scalar(select(func.count()).select_from(GiftPaymentReceipt)) == 1
        assert await session.scalar(select(func.count()).select_from(AdGiftAttribution)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ("stars", "wayforpay", "wayforpay_sandbox"))
async def test_legacy_collage_ad_counts_only_verified_payment_once(crm, monkeypatch, tmp_path, provider):
    from app.crm import ad_drafts
    from app.services.stars import OrderRef, record_payment

    endpoint = "/crm/api/ads/drafts"
    monkeypatch.setattr(ad_drafts, "live_bot_name", AsyncMock(return_value="MenuDishesForLove_bot"))
    response = await crm.client.post(endpoint, headers=signed(), json={
        "title": "Stars collage", "channel": "instagram", "product": "gift",
    })
    assert response.status_code == 201
    code = response.json()["code"]
    photo = tmp_path / "synthetic.jpg"
    photo.write_bytes(b"fictional collage example")
    async with crm.factory() as session:
        assert await ad_drafts.record_start(session, code, 63, crm.settings)
        assert await ad_drafts.record_create_click(session, code, "gift", 63, crm.settings)
        order = WallpaperOrder(
            telegram_user_id=63, amount=Decimal("10.00"), stars_amount=5,
            mobile_path=str(photo), desktop_path=str(photo), paid=False,
        )
        vip = WallpaperOrder(
            telegram_user_id=63, amount=Decimal("0.00"), stars_amount=0,
            mobile_path=str(photo), desktop_path=str(photo), paid=True, payment_system="vip_bypass",
        )
        isolated = WallpaperOrder(
            telegram_user_id=64, amount=Decimal("10.00"), stars_amount=5,
            mobile_path=str(photo), desktop_path=str(photo), paid=False,
        )
        session.add_all([order, vip, isolated])
        await session.commit()

    async def stats():
        report = (await crm.client.get(endpoint, headers=signed())).json()["items"][0]
        return report["approved_orders"], report["paid_orders"]

    for item in (order, vip, isolated, order):
        await ad_drafts.attribute_collage_for_payment(crm.factory, item, crm.settings)
    assert await stats() == (1, 0)
    if provider == "stars":
        ref = OrderRef("wallpaper", order.id, 63, 5)
        assert await record_payment(crm.factory, ref, "fictional-star-charge") == "new"
        assert await record_payment(crm.factory, ref, "fictional-star-charge") == "same"
    else:
        from app.services.wayforpay import WayForPayService, apply_verified_payment

        service = WayForPayService(crm.settings.model_copy(update={
            "wayforpay_test_mode": provider == "wayforpay_sandbox",
            "wayforpay_merchant_account": "fixture-merchant",
            "wayforpay_merchant_secret_key": SecretStr("fixture-secret-no-network"),
        }))
        async with crm.factory() as session:
            payment, _ = await service.create_checkout(
                session, telegram_user_id=63, product="wallpaper", reference_id=order.id,
                description="Synthetic collage", amount_override=order.amount,
            )
            # Simulate receipt delivery after signature validation; no provider call.
            for _ in range(2):
                assert await apply_verified_payment(session, payment, {"transactionStatus": "Approved"})

    expected = (1, 0 if provider == "wayforpay_sandbox" else 1)
    assert await stats() == expected
    assert (await crm.client.post(f"{endpoint}/{code}/archive", headers=signed())).status_code == 200
    assert await stats() == expected


@pytest.mark.asyncio
async def test_instagram_menu_funnel_is_product_scoped_and_counts_real_payments(crm, monkeypatch):
    from datetime import timedelta

    from sqlalchemy import update

    from app.crm import ad_drafts
    from app.crm.models import AdMenuAttribution, AdStart

    endpoint = "/crm/api/ads/drafts"
    headers = signed()
    monkeypatch.setattr(ad_drafts, "live_bot_name", AsyncMock(return_value="MenuDishesForLove_bot"))

    async def link(name, product="kids_menu", channel="instagram"):
        r = await crm.client.post(
            endpoint, headers=headers, json={"title": name, "product": product, "channel": channel},
        )
        assert r.status_code == 201, r.text
        return r.json()["code"]

    old = await link("Old creative")
    new = await link("New creative")
    adult = await link("Adult menu", "menu")
    social = await link("Organic", channel="telegram")
    expired = await link("Expired creative")
    bind = f"{endpoint}/{new}/instagram"
    assert (await crm.client.put(bind, headers=signed(12, "VipPerson"), json={"ad_id": "1001"})).status_code == 403
    assert (await crm.client.put(bind, headers=headers, json={"ad_id": "wrong"})).status_code == 422
    assert (await crm.client.put(bind, headers=headers, json={"ad_id": "1001"})).status_code == 200
    assert (await crm.client.put(bind, headers=headers, json={"ad_id": "1001"})).status_code == 200
    assert (await crm.client.put(bind, headers=headers, json={"ad_id": "2002"})).status_code == 409
    assert (await crm.client.put(f"{endpoint}/{old}/instagram", headers=headers, json={"ad_id": "1001"})).status_code == 409
    assert (await crm.client.put(f"{endpoint}/{social}/instagram", headers=headers, json={"ad_id": "1002"})).status_code == 404

    async with crm.factory() as s:
        for code in [old, new, adult, social]:
            assert await ad_drafts.record_start(s, code, 902267321, crm.settings)
        assert not await ad_drafts.record_start(s, new, 902267321, crm.settings)
        assert await ad_drafts.record_start(s, expired, 902267322, crm.settings)
        await s.execute(update(AdStart).where(AdStart.code == expired).values(
            last_started_at=datetime.now(UTC) - timedelta(days=8),
        ))
        customer = Customer(telegram_user_id=902267321, name="Sample", phone="1234567", country="UA", city="Kyiv")
        s.add(customer)
        await s.flush()
        scenarios = [
            ("kids_menu", "wayforpay", 902267321, new),
            ("kids_menu", "vip_bypass", 902267321, new),
            ("menu", "telegram_stars", 902267321, adult),
            ("kids_menu", "portmone_sandbox", 902267321, new),
            ("kids_menu", "telegram_stars", 902267322, None),
        ]
        for product, system, actor, code in scenarios:
            menu = Menu(
                customer_id=customer.id, status=MenuStatus.QUEUED, is_paid=True,
                payment_system=system, paid_at=datetime.now(UTC),
            )
            s.add(menu)
            await s.flush()
            await ad_drafts.attribute_approved_menu(
                s, menu_id=menu.id, telegram_id=actor, product=product, settings=crm.settings,
            )
            matched = await s.get(AdMenuAttribution, menu.id)
            assert (matched.code if matched else None) == code
        await s.commit()
        assert await ad_drafts.record_start(s, new, 902267322, crm.settings)
        assert await ad_drafts.record_start(s, old, 902267322, crm.settings)
        assert not await ad_drafts.record_start(s, new, 902267322, crm.settings)

    result = await crm.client.get(endpoint, headers=headers)
    assert "902267321" not in result.text and "lookup_hash" not in result.text
    rows = {row["code"]: row for row in result.json()["items"]}
    assert rows[new]["meta_ad_id"] == "1001" and rows[new]["unique_starts"] == 2
    assert (rows[new]["approved_orders"], rows[new]["paid_orders"]) == (3, 1)
    assert (rows[adult]["approved_orders"], rows[adult]["paid_orders"]) == (1, 1)
    assert (rows[old]["approved_orders"], rows[social]["approved_orders"], rows[expired]["approved_orders"]) == (0, 0, 0)


@pytest.mark.asyncio
async def test_meta_report_reads_only_instagram_placements_and_pages_safely():
    from app.crm.instagram_ads import fetch_instagram

    requests = []

    def handle(request):
        requests.append(request)
        assert request.method == "GET" and request.url.host == "graph.facebook.com"
        assert request.headers["Authorization"] == "Bearer token-only-in-header"
        assert "token-only-in-header" not in str(request.url)
        if not request.url.path.endswith("/insights"):
            return httpx.Response(200, json={"name": "Test Ads", "currency": "UAH", "timezone_name": "Europe/Kyiv"})
        assert request.url.params["breakdowns"] == "publisher_platform,platform_position"
        assert request.url.params["level"] == "ad"
        common = {"campaign_id": "1010", "campaign_name": "Menus", "adset_id": "1234", "ad_id": "1001",
                  "ad_name": "School of Magic", "impressions": "100", "inline_link_clicks": "5"}
        if request.url.params.get("after"):
            return httpx.Response(200, json={"data": [
                {**common, "publisher_platform": "instagram", "platform_position": "reels", "spend": "1.25"},
            ]})
        return httpx.Response(200, json={"data": [
            {**common, "publisher_platform": "instagram", "platform_position": "story", "spend": "5.50"},
            {**common, "publisher_platform": "facebook", "platform_position": "feed", "spend": "999.99"},
        ], "paging": {"next": "https://untrusted.invalid/never-follow", "cursors": {"after": "cursor"}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        report = await fetch_instagram(
            client, {"api_version": "v24.0", "ad_account_id": "1234"}, {"access_token": "token-only-in-header"}, 7,
        )
    assert len(requests) == 3 and not report["truncated"]
    assert report["scope"] == "instagram" and report["spend"] == "6.75"
    assert (report["impressions"], report["link_clicks"], report["timezone"]) == (200, 10, "Europe/Kyiv")
    assert [(x["position"], x["spend"]) for x in report["ads"][0]["placements"]] == [("story", "5.50"), ("reels", "1.25")]
    assert "token-only-in-header" not in json.dumps(report)


@pytest.mark.asyncio
async def test_product_catalog_is_the_single_price_source_for_crm_and_bot(crm):
    from app.bot.public_prices import render_prices

    endpoint = "/crm/api/product-catalog"
    owner = signed()
    vip = signed(101, "VipPerson")
    assert (await crm.client.get(endpoint)).status_code == 401
    assert (await crm.client.get(endpoint, headers=vip)).status_code == 403
    changes = {"rows": {
        "menu": {"visibility": "off", "prices": {"stars": "120", "uah": "299.00", "usd": "8.25"}},
        "gift": {"visibility": "public", "prices": {"stars": "80", "uah": "199.00", "usd": "5.00"}},
        "video": {"visibility": "test", "prices": {"stars": "50", "uah": "100.00", "usd": "4.00"}},
        "little_legend": {"prices": {"stars": "250", "uah": "500", "usd": "10"}},
    }}
    assert (await crm.client.patch(endpoint, headers=vip, json=changes)).status_code == 403
    result = await crm.client.patch(endpoint, headers=owner, json=changes)
    assert result.status_code == 200, result.text
    shown = await crm.client.get(endpoint, headers=owner)
    assert shown.headers["Cache-Control"] == "private, no-store"
    rows = {row["id"]: row for row in shown.json()["rows"]}
    assert rows["menu"]["prices"] == {"stars": "120", "uah": "299.00", "usd": "8.25"}
    assert rows["menu"]["visibility"] == "off"
    assert rows["gift_and_video"]["prices"] == {"stars": "130", "uah": "299.00", "usd": "9.00"}
    assert rows["gift_and_video"]["computed"] is True

    invalid = {"rows": {"menu": {"visibility": "public", "prices": {"usd": "15.999"}}}}
    assert (await crm.client.patch(endpoint, headers=owner, json=invalid)).status_code == 422
    assert (await crm.client.patch(endpoint, headers=owner, json={"rows": {"gift_and_video": {"prices": {"usd": "1"}}}})).status_code == 422

    async with crm.factory() as s:
        assert (await s.get(AppSetting, "product_availability_menu")).value == "off"
        assert (await s.get(AppSetting, "menu_price_uah")).value == "299.00"
        assert (await s.get(AppSetting, "catalog_menu_price_usd")).value == "8.25"
        regular = await render_prices(s, "ru", settings=crm.settings, telegram_id=102)
        assert "Меню" not in regular and "Видеоистория" not in regular and "Коллаж + видео" not in regular
        assert "199.00 грн" in regular and "5.00 USD" in regular
        sandbox = crm.settings.model_copy(update={"wayforpay_test_mode": True})
        vip_text = await render_prices(s, "ru", settings=sandbox, telegram_id=101, username="vipperson")
        assert vip_text == (
            "<b>💳 Цены</b>\n\n"
            "<b>Меню</b>\n120 ⭐ · 299.00 грн · 8.25 USD\n\n"
            "<b>Коллаж</b>\n80 ⭐ · 199.00 грн · 5.00 USD\n\n"
            "<b>Видеоистория</b>\n50 ⭐ · 100.00 грн · 4.00 USD\n\n"
            "<b>Коллаж + видео</b>\n130 ⭐ · 299.00 грн · 9.00 USD\n\n"
            "<b>Детская книга (PDF)</b>\n250 ⭐ · 500.00 грн · 10.00 USD"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt_delivery", (False, True))
async def test_collage_campaign_through_stars_delivery_and_report(crm, monkeypatch, tmp_path, interrupt_delivery):
    """Exercise actual Telegram routing, disk I/O and Mini CRM; no network or generation provider."""
    from io import BytesIO
    from pathlib import Path
    from zipfile import ZipFile

    from aiogram import Bot, Dispatcher
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import (
        AnswerPreCheckoutQuery,
        CreateInvoiceLink,
        GetFile,
        SendDocument,
        SendMessage,
        SendPhoto,
    )
    from aiogram.types import Update
    from PIL import Image

    from app.bot.handlers import stars, wallpaper
    from app.bot.states.wallpaper import WallpaperStates
    from app.crm import ad_drafts
    from app.services.stars import parse_payload

    bot_name = "MenuDishesForLove_bot"
    visitor = 63
    config = crm.settings.model_copy(update={
        "storage_root": tmp_path / "volume", "gift_unified_checkout_enabled": False,
        "gift_price_stars": 5, "usd_exchange_rate": 40, "wayforpay_test_mode": False,
        "wayforpay_merchant_account": "", "portmone_test_mode": False,
        "print_poster_width_mm": 30, "print_poster_height_mm": 40, "print_dpi": 72,
    })
    for module in (start, wallpaper, stars):
        monkeypatch.setattr(module, "get_settings", lambda: config)
    monkeypatch.setattr(stars, "async_session_maker", crm.factory)
    monkeypatch.setattr(ad_drafts, "live_bot_name", AsyncMock(return_value=bot_name))
    endpoint = "/crm/api/ads/drafts"
    draft_response = await crm.client.post(endpoint, headers=signed(), json={
        "title": "Synthetic collage smoke", "product": "gift", "channel": "instagram",
    })
    assert draft_response.status_code == 201
    draft = draft_response.json()
    generated = []
    outbound = []
    fail_once = interrupt_delivery
    uploaded = BytesIO()
    Image.new("RGB", (360, 480), "#6a1d30").save(uploaded, "JPEG")

    class Planner:
        def __init__(self, settings):
            pass

        async def plan(self, *, photos, goals, lang):
            assert len(photos) == 1 and len(goals) == 5 and lang == "ru"
            return SimpleNamespace(assignments=(0,) * 5, scenes=("a",) * 5, ai_cost_usd=Decimal("0.01"))

    class Renderer:
        total_cost_usd = Decimal("0.40")

        def __init__(self, *, output_dir, model, quality):
            self.output_dir = output_dir

        async def generate_goal_story(self, **kwargs):
            generated.append(kwargs)
            self.output_dir.mkdir(parents=True, exist_ok=True)
            output = {}
            for name, size in (("mobile", (108, 192)), ("desktop", (192, 108))):
                output[name] = self.output_dir / f"{name}.png"
                Image.new("RGB", size, "#6a1d30").save(output[name])
            return output

    async def download(_bot, file, *, destination):
        destination.write(uploaded.getvalue())

    async def send(_bot, method, **kwargs):
        nonlocal fail_once
        if isinstance(method, GetFile):
            return SimpleNamespace(file_path="fixture.jpg")
        if isinstance(method, SendDocument) and fail_once:
            fail_once = False
            raise TelegramBadRequest(method=method, message="simulated interrupted file delivery")
        outbound.append(method)
        if isinstance(method, CreateInvoiceLink):
            return "https://example.invalid/synthetic-stars-invoice"
        if isinstance(method, SendMessage):
            return SimpleNamespace(message_id=321, delete=AsyncMock())

    monkeypatch.setattr(wallpaper, "GoalScenePlanner", Planner)
    monkeypatch.setattr(wallpaper, "ReplicateVisionBoardRenderer", Renderer)
    monkeypatch.setattr(Bot, "__call__", send)
    monkeypatch.setattr(Bot, "download", download)

    include_routers = Dispatcher.include_routers

    def isolated_include(dispatcher, *routers):
        for child in routers:
            monkeypatch.setattr(child, "_parent_router", None)
        return include_routers(dispatcher, *routers)

    monkeypatch.setattr(Dispatcher, "include_routers", isolated_include)
    bot = Bot("12345:dummy")
    dispatcher = main.create_dispatcher(config, SimpleNamespace(session_factory=crm.factory), object())
    context = dispatcher.fsm.get_context(bot=bot, chat_id=visitor, user_id=visitor)
    counter = 0
    user = {"id": visitor, "is_bot": False, "first_name": "Synthetic", "language_code": "ru"}
    chat = {"id": visitor, "type": "private"}

    async def dispatch(**events):
        nonlocal counter
        counter += 1
        outbound.clear()
        await dispatcher.feed_update(bot, Update.model_validate({"update_id": counter, **events}))

    async def message(**fields):
        await dispatch(message={"date": 1700000000, "message_id": counter + 1, "chat": chat, "from": user, **fields})

    async def press(button):
        await dispatch(callback_query={
            "id": str(counter + 1), "from": user, "chat_instance": "fixture", "data": button,
            "message": {"date": 1700000000, "message_id": 321, "chat": chat},
        })

    def buttons():
        return [
            button.callback_data
            for call in outbound if isinstance(call, (SendMessage, SendPhoto))
            and hasattr(call.reply_markup, "inline_keyboard")
            for row in call.reply_markup.inline_keyboard for button in row if button.callback_data is not None
        ]

    async def stats():
        response = await crm.client.get(endpoint, headers=signed())
        assert response.status_code == 200
        item = next(x for x in response.json()["items"] if x["code"] == draft["code"])
        return tuple(item[k] for k in ("unique_starts", "unique_create_clicks", "approved_orders", "paid_orders"))

    try:
        _, _, payload = draft["link"].partition("?start=")
        await message(text=f"/start {payload}")
        await press(next(b for b in buttons() if b.startswith("ad_lang:ru:")))
        await press(next(b for b in buttons() if b.startswith("ad_create:gift:")))
        assert await context.get_state() == WallpaperStates.waiting_for_photo.state
        assert await stats() == (1, 1, 0, 0)
        await message(photo=[{"file_id": "fixture", "file_unique_id": "fixture", "width": 360, "height": 480}])
        await press(next(b for b in buttons() if b == "gift_photos_done"))
        await press(next(b for b in buttons() if b == "gift_product:collage"))
        await message(text="\n".join(("Вечер вдвоём", "Путешествие", "Новая книга", "Сад", "Встреча с друзьями")))
        assert not any(isinstance(m, CreateInvoiceLink) for m in outbound)
        await press(next(b for b in buttons() if b == "gift_continue_goals"))
        invoice = next(m for m in outbound if isinstance(m, CreateInvoiceLink))
        ref = parse_payload(invoice.payload)
        assert ref and invoice.currency == "XTR" and ref.stars == 5
        assert await stats() == (1, 1, 1, 0)
        assert len(generated) == 1

        async def pre_checkout(price):
            await dispatch(pre_checkout_query={
                "id": str(counter + 1), "from": user, "invoice_payload": invoice.payload,
                "currency": "XTR", "total_amount": price,
            })
            return next(m.ok for m in outbound if isinstance(m, AnswerPreCheckoutQuery))

        assert not await pre_checkout(6)
        assert await pre_checkout(5)
        receipt = {
            "currency": "XTR", "total_amount": 5, "invoice_payload": invoice.payload,
            "telegram_payment_charge_id": "synthetic-charge", "provider_payment_charge_id": "",
        }
        # An already-issued order may be paid while the bot is on a different
        # step. The receipt must not be consumed by that step's generic handler.
        await context.set_state(WallpaperStates.waiting_for_goals)
        await message(successful_payment=receipt)
        if interrupt_delivery:
            assert not any(isinstance(m, SendDocument) for m in outbound)
            retry_button = next(b for b in buttons() if b == f"check_pay_{ref.order_id}")
            await press(retry_button)
        files = [Path(m.document.path) for m in outbound if isinstance(m, SendDocument)]
        assert len(files) == 3 and {p.suffix for p in files} == {".png", ".zip"}
        with ZipFile(next(p for p in files if p.suffix == ".zip")) as archive:
            assert {"mobile_original.png", "desktop_original.png", "PRINT_INFO.txt"} <= set(archive.namelist())
        assert await stats() == (1, 1, 1, 1)

        await message(successful_payment=receipt)
        assert not outbound and len(generated) == 1
        assert await stats() == (1, 1, 1, 1)
        async with crm.factory() as session:
            order = await session.get(WallpaperOrder, ref.order_id)
            assert order.paid_at is not None and order.payment_id == "synthetic-charge"
            assert await session.scalar(select(func.count()).select_from(WallpaperOrder)) == 1
    finally:
        await dispatcher.fsm.close()
        await bot.session.close()


@pytest.mark.asyncio
async def test_collage_reentry_recovers_durable_draft_and_protects_new_photos(crm, monkeypatch, tmp_path):
    """Exercise the same create/resume buttons after discarding in-memory FSM state."""
    from aiogram import Bot, Dispatcher
    from aiogram.methods import AnswerCallbackQuery, SendMessage
    from aiogram.types import Update

    from app.bot.handlers import wallpaper
    from app.bot.states.wallpaper import WallpaperStates
    from app.services.gift_drafts import load_gift_draft, store_gift_draft

    owner = 73
    settings = crm.settings.model_copy(update={"storage_root": tmp_path, "gift_unified_checkout_enabled": False})
    for module in (start, wallpaper):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    photo = settings.uploads_dir / "wallpapers" / str(owner) / "portrait.jpg"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"synthetic old photo")
    archived = settings.generated_dir / "wallpapers" / str(owner) / "completed" / "mobile.png"
    archived.parent.mkdir(parents=True)
    archived.write_bytes(b"saved earlier purchase")
    other = settings.uploads_dir / "wallpapers" / str(owner + 1) / "portrait.jpg"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"another person's fixture")
    goals = ["Ужин", "Книга", "Путешествие", "Сад", "Друг"]
    await store_gift_draft(
        crm.factory, user_id=owner, product_choice="collage", goals=goals,
        photo_paths=[photo], style="light", language="ru", stage="ready",
    )

    outbound = []

    async def capture(_bot, method, **kwargs):
        outbound.append(method)

    render = AsyncMock()
    monkeypatch.setattr(Bot, "__call__", capture)
    monkeypatch.setattr(wallpaper, "generate_wallpapers", render)
    include_routers = Dispatcher.include_routers

    def isolated_include(dispatcher, *routers):
        for child in routers:
            monkeypatch.setattr(child, "_parent_router", None)
        return include_routers(dispatcher, *routers)

    monkeypatch.setattr(Dispatcher, "include_routers", isolated_include)
    bot = Bot("12345:dummy")
    dispatcher = main.create_dispatcher(settings, SimpleNamespace(session_factory=crm.factory), object())
    context = dispatcher.fsm.get_context(bot=bot, chat_id=owner, user_id=owner)
    update_id = 0

    async def press(data, actor=owner):
        nonlocal update_id
        update_id += 1
        outbound.clear()
        await dispatcher.feed_update(bot, Update.model_validate({
            "update_id": update_id,
            "callback_query": {
                "id": str(update_id),
                "data": data,
                "from": {"id": actor, "is_bot": False, "first_name": "Synthetic", "language_code": "en"},
                "chat_instance": "fixture",
                "message": {"message_id": update_id, "date": 1700000000, "chat": {"id": actor, "type": "private"}},
            },
        }))

    def keys():
        return [
            button.callback_data
            for call in outbound if isinstance(call, SendMessage) and hasattr(call.reply_markup, "inline_keyboard")
            for row in call.reply_markup.inline_keyboard for button in row
        ]

    try:
        # No saved conversation state, just the DB and mounted files.
        assert await context.get_data() == {}
        await press("prod_manifestation")
        assert "gift_resume" in keys()
        stale = next(key for key in keys() if key.startswith("gift_restart:"))
        assert photo.read_bytes() == b"synthetic old photo"
        await press("gift_resume")
        data = await context.get_data()
        assert (data["lang"], data["style"], data["gift_product"], data["goals"]) == ("ru", "light", "collage", goals)
        assert await context.get_state() == WallpaperStates.waiting_for_goals.state
        assert "gift_continue_goals" in keys()
        render.assert_not_awaited()
        await press("gift_style:color")
        assert (await load_gift_draft(crm.factory, owner)).style == "color"
        await context.clear()
        await press("prod_manifestation")
        await press("gift_resume")
        assert (await context.get_data())["style"] == "color"

        # An old discard button and a click from a different owner cannot
        # erase this user's draft even if the callback payload is reused.
        await press(stale)
        assert outbound[0].show_alert
        await press(stale, owner + 1)
        assert isinstance(outbound[0], AnswerCallbackQuery) and outbound[0].show_alert
        assert photo.exists() and other.exists()

        await press("gift_continue_goals")
        assert render.await_count == 1
        assert render.await_args.args[0].from_user.id == owner
        # Until the explicit button click no expensive action was run.
        assert await context.get_state() == WallpaperStates.generating.state

        await context.clear()  # Another process restart before we act on the draft.
        await press("prod_manifestation")
        outdated = next(key for key in keys() if key.startswith("gift_restart:"))
        photo.write_bytes(b"newly uploaded contents at the same filename")
        extra = photo.with_name("photo_99.jpg")
        extra.write_bytes(b"additional photo in the same draft")
        assert wallpaper.upload_paths(settings, owner) == [photo, extra]
        await press(outdated)
        assert outbound[0].show_alert and photo.exists() and extra.exists()
        await press("prod_manifestation")
        await press(next(key for key in keys() if key.startswith("gift_restart:")))
        assert not photo.exists() and other.exists() and archived.exists()
        assert await load_gift_draft(crm.factory, owner) is None
        assert await context.get_state() == WallpaperStates.waiting_for_photo.state
    finally:
        await dispatcher.fsm.close()
        await bot.session.close()


async def test_archive_requires_owner_and_exact_confirmation(crm, monkeypatch):
    from unittest.mock import Mock

    from app.crm import menu_archive

    copy = Mock()
    monkeypatch.setattr(menu_archive, "archive_copy", copy)
    endpoint = "/crm/api/orders/menu/145/archive"
    payload = {"confirmation": "АРХИВИРОВАТЬ"}
    owner_header = signed()
    vip_header = signed(777, "VipPerson")
    assert (await crm.client.post(endpoint, json=payload)).status_code == 401
    assert (await crm.client.post(endpoint, headers=vip_header, json=payload)).status_code == 403
    assert (await crm.client.post(endpoint, headers=owner_header, json={"confirmation": "yes"})).status_code == 422
    monkeypatch.setattr(menu_archive, "configured", lambda: False)
    assert (await crm.client.post(endpoint, headers=owner_header, json=payload)).status_code == 503
    copy.assert_not_called()


async def test_archives_only_registered_completed_menu_pdf(crm, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from app.crm import menu_archive, storage_artifacts
    from app.database.models import FileKind, GeneratedFile

    await seed(crm)
    monkeypatch.setattr(crm.settings, "storage_root", tmp_path)
    pdf = tmp_path / "generated/1/food_porn_menu_1_A3_print.pdf"
    pdf.parent.mkdir(parents=True)
    original = b"%PDF-1.6\n" + b"t" * 1100
    pdf.write_bytes(original)
    async with crm.factory() as session:
        session.add(GeneratedFile(menu_id=1, kind=FileKind.PRINT_PDF, path=str(pdf)))
        await session.commit()
    monkeypatch.setattr(menu_archive, "configured", lambda: True)
    copy = Mock(return_value=menu_archive.ArchiveReceipt("verified", len(original), "etag"))
    register = AsyncMock(return_value=1)
    monkeypatch.setattr(menu_archive, "archive_copy", copy)
    monkeypatch.setattr(storage_artifacts, "register", register)
    payload = {"confirmation": "АРХИВИРОВАТЬ"}

    draft = await crm.client.post("/crm/api/orders/menu/4/archive", headers=signed(), json=payload)
    assert draft.status_code == 409
    copy.assert_not_called()
    result = await crm.client.post("/crm/api/orders/menu/1/archive", headers=signed(), json=payload)
    assert result.status_code == 200, result.text
    assert result.json() == {"status": "verified", "bytes": len(original), "local_preserved": True}
    copy.assert_called_once_with(tmp_path, "generated/1/food_porn_menu_1_A3_print.pdf")
    assert register.await_args.kwargs["order_id"] == "1"
    assert register.await_args.kwargs["bucket"] == menu_archive.BUCKET
    assert pdf.read_bytes() == original


@pytest.mark.asyncio
async def test_auto_archive_policy_is_owner_only_opt_in_and_persisted(crm, tmp_path, monkeypatch):
    from app.crm import menu_archive

    crm.settings.storage_root = tmp_path
    endpoint = "/crm/api/storage/menu-archive-policy"
    monkeypatch.setattr(menu_archive, "configured", lambda: False)
    default = await crm.client.get("/crm/api/storage", headers=signed())
    assert default.json()["archive_auto"] == {"enabled": False, "days": 2, "configured": False}
    payload = {"enabled": True, "days": 3}
    assert (await crm.client.put(endpoint, json=payload)).status_code == 401
    vip = signed(51, username="VipPerson")
    assert (await crm.client.put(endpoint, headers=vip, json=payload)).status_code == 403
    assert (await crm.client.put(endpoint, headers=signed(), json=payload)).status_code == 409
    for invalid in (0, 366, True, "2", 2.5):
        resp = await crm.client.put(endpoint, headers=signed(), json={**payload, "days": invalid})
        assert resp.status_code == 422
    monkeypatch.setattr(menu_archive, "configured", lambda: True)
    assert (await crm.client.put(endpoint, headers=signed(), json=payload)).status_code == 200
    stored = await crm.client.get("/crm/api/storage", headers=signed())
    assert stored.json()["archive_auto"] == {**payload, "configured": True}
    assert (await crm.client.put(endpoint, headers=signed(), json={**payload, "enabled": False})).status_code == 200


@pytest.mark.asyncio
async def test_auto_archive_selects_old_ready_pdf_preserves_files_and_records_once(crm, tmp_path, monkeypatch):
    from datetime import timedelta
    from unittest.mock import Mock

    from sqlalchemy import Integer, text

    from app.crm import menu_archive, menu_archive_auto, storage_artifacts

    await seed(crm)
    # SQLite requires the exact INTEGER type for auto-assigned row IDs;
    # PostgreSQL's production schema uses a BIGSERIAL identity.
    original_type = storage_artifacts.artifacts.c.id.type
    storage_artifacts.artifacts.c.id.type = Integer()
    try:
        async with crm.engine.begin() as connection:
            await connection.run_sync(storage_artifacts.metadata.create_all)
    finally:
        storage_artifacts.artifacts.c.id.type = original_type
    now = datetime.now(UTC)
    old = now - timedelta(days=3)
    fresh = now - timedelta(days=1)
    for menu_id in (1, 2, 3, 4, 5):
        path = tmp_path / f"generated/{menu_id}/food_porn_menu_{menu_id}_A3_print.pdf"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"test")
        async with crm.factory() as session:
            menu = await session.get(Menu, menu_id)
            menu.updated_at = fresh if menu_id == 2 else old
            menu.processing_token = "active" if menu_id == 5 else None
            session.add(GeneratedFile(
                menu_id=menu_id, kind=FileKind.PRINT_PDF, path=str(path),
                updated_at=fresh if menu_id == 3 else old,
            ))
            await session.commit()
    copy = Mock(return_value=menu_archive.ArchiveReceipt("verified-test", 4, "etag"))
    monkeypatch.setattr(menu_archive, "archive_copy", copy)
    monkeypatch.setattr(menu_archive, "configured", lambda: True)
    await menu_archive_auto.run_batch(crm.factory, tmp_path, now=now)
    copy.assert_not_called()
    async with crm.factory() as session:
        await menu_archive_auto.save_policy(session, True, 4)
        await session.commit()
    await menu_archive_auto.run_batch(crm.factory, tmp_path, now=now)
    copy.assert_not_called()
    async with crm.factory() as session:
        await menu_archive_auto.save_policy(session, True, 2)
        await session.commit()
    await menu_archive_auto.run_batch(crm.factory, tmp_path, now=now)
    await menu_archive_auto.run_batch(crm.factory, tmp_path, now=now)
    copy.assert_called_once_with(tmp_path, "generated/1/food_porn_menu_1_A3_print.pdf")
    assert len(list(tmp_path.glob("generated/*/*.pdf"))) == 5
    async with crm.factory() as session:
        assert await session.scalar(text("SELECT COUNT(*) FROM crm_storage_artifacts")) == 1
        log = await session.scalar(select(Audit).where(Audit.action == "storage.menu.archive_auto_verified"))
        assert log is not None


@pytest.mark.asyncio
async def test_archive_offload_guards_and_order_delivery(crm, tmp_path, monkeypatch):
    from datetime import timedelta
    from io import BytesIO

    from app.crm import menu_archive, menu_archive_evict, storage_artifacts
    from app.database.models import ScheduledDelivery, ShareLink
    from app.services import scheduled_delivery

    await seed(crm)
    crm.settings.storage_root = tmp_path
    menu_folder = tmp_path / "generated" / "1"
    menu_folder.mkdir(parents=True)
    booklet = menu_folder / "food_porn_menu_1_A3_print.pdf"
    recipe = menu_folder / "food_porn_recipe_sheet_1.pdf"
    raw = b"%PDF-1.6\n" + b"a" * 1200
    booklet.write_bytes(raw)
    recipe.write_bytes(raw.replace(b"a", b"b"))
    key = f"food-porn/menu/v1/1/{hashlib.sha256(raw).hexdigest()}/{booklet.name}"
    token = "t" * 32
    now = datetime.now(UTC)
    pulse = now + timedelta(days=3)
    async with crm.engine.begin() as connection:
        await connection.run_sync(storage_artifacts.metadata.create_all)
    async with crm.factory() as session:
        menu = await session.get(Menu, 1)
        menu.created_at = menu.updated_at = now
        menu.source_channel = "telegram"
        session.add_all([
            GeneratedFile(menu_id=1, kind=FileKind.PRINT_PDF, path=str(booklet), updated_at=now),
            GeneratedFile(menu_id=1, kind=FileKind.RECIPE_SHEET, path=str(recipe), updated_at=now),
            ShareLink(token=token, kind="menu", reference_id="1", owner_telegram_id=10),
        ])
        await session.execute(storage_artifacts.artifacts.insert().values(
            id=1, bot_id="food_porn", connection=menu_archive.CONNECTION,
            bucket=menu_archive.BUCKET, object_key=key, order_type="menu", order_id="1",
            kind="print_pdf", bytes=len(raw), etag="trusted",
            state="protected", retention_hold=True, registered_at=now, updated_at=now,
        ))
        await session.commit()

    class Body(BytesIO):
        def iter_chunks(self, chunk_size):
            while chunk := self.read(chunk_size):
                yield chunk

    class Store:
        corrupt = False

        def get_object(self, Bucket, Key):
            assert Bucket == menu_archive.BUCKET and Key == key
            data = raw[:-1] + b"?" if self.corrupt else raw
            return {"Body": Body(data), "ContentLength": len(data), "ETag": '"trusted"'}

    remote = Store()
    monkeypatch.setattr(menu_archive, "_client", lambda: remote)
    monkeypatch.setattr(menu_archive, "configured", lambda: True)
    settings_path = "/crm/api/storage/menu-archive-disk-release"
    confirmation = {"enabled": True, "confirmation": "ОСВОБОЖДАТЬ ДИСК"}
    assert (await crm.client.put(settings_path, headers=signed(), json=confirmation)).status_code == 409
    assert (await crm.client.put("/crm/api/storage/menu-archive-policy", headers=signed(),
                                json={"enabled": True, "days": 2})).status_code == 200
    assert (await crm.client.put(settings_path, headers=signed(10), json=confirmation)).status_code == 403
    assert (await crm.client.put(settings_path, headers=signed(), json={"enabled": True})).status_code == 422
    assert (await crm.client.put(settings_path, headers=signed(), json=confirmation)).status_code == 200
    # An order already present when the user opts in remains local.
    await menu_archive_evict.run_batch(crm.factory, tmp_path, now=pulse)
    assert booklet.read_bytes() == raw
    async with crm.factory() as session:
        menu = await session.get(Menu, 1)
        menu.created_at = menu.updated_at = now + timedelta(seconds=1)
        await session.commit()
    await menu_archive_evict.run_batch(crm.factory, tmp_path, now=now + timedelta(days=1))
    assert booklet.exists()
    remote.corrupt = True
    await menu_archive_evict.run_batch(crm.factory, tmp_path, now=pulse)
    assert booklet.read_bytes() == raw
    remote.corrupt = False
    booklet.write_bytes(raw[:-1] + b"!")
    await menu_archive_evict.run_batch(crm.factory, tmp_path, now=pulse)
    assert booklet.read_bytes().endswith(b"!")
    booklet.write_bytes(raw)

    await menu_archive_evict.run_batch(crm.factory, tmp_path, now=pulse)
    await menu_archive_evict.run_batch(crm.factory, tmp_path, now=pulse)
    assert not booklet.exists() and recipe.exists()
    async with crm.factory() as session:
        assert await session.get(Menu, 1) is not None
        assert await session.scalar(select(func.count(Audit.id)).where(
            Audit.action == "storage.menu.local_released",
        )) == 1

    assert (await crm.client.get("/miniapp/api/menus/1/files/pdf", headers=signed(10))).content == raw
    assert (await crm.client.get("/miniapp/api/menus/1/files/pdf", headers=signed(11))).status_code == 404
    shared = await crm.client.get(f"/miniapp/open/{token}/media/download")
    assert shared.status_code == 200 and shared.content == raw
    details = await crm.client.get("/crm/api/orders/menu/1", headers=signed())
    assert details.json()["actions"]["resend"] is True
    send = AsyncMock()
    monkeypatch.setattr(main.app.state, "bot", SimpleNamespace(send_media_group=send), raising=False)
    resend = await crm.client.post("/crm/api/orders/menu/1/action", headers=signed(),
                                   json={"action": "resend", "confirmation": "ОТПРАВИТЬ"})
    assert resend.status_code == 200, resend.text
    assert send.await_args.kwargs["media"][0].media.data == raw

    async def check_email(address, subject, documents):
        assert (await documents[0].read()) == raw
        assert documents[1] == recipe

    emailed = AsyncMock(side_effect=check_email)
    monkeypatch.setattr(api, "send_ready_order_email", emailed)
    email = await crm.client.post("/miniapp/api/menus/1/email", headers=signed(10),
                                  json={"email": "test@example.com"})
    assert email.status_code == 200, email.text
    emailed.assert_awaited_once()

    scheduled = await crm.client.post("/miniapp/api/deliveries/schedule", headers=signed(10), json={
        "kind": "menu", "reference_id": "1", "email": "test@example.com",
        "send_at": (now + timedelta(hours=1)).isoformat(),
    })
    assert scheduled.status_code == 200, scheduled.text
    async with crm.factory() as session:
        delivery = await session.get(ScheduledDelivery, scheduled.json()["id"])
        delivery.send_at = now - timedelta(seconds=1)
        await session.commit()
    monkeypatch.setattr(scheduled_delivery, "get_settings", lambda: crm.settings)
    monkeypatch.setattr(scheduled_delivery, "send_ready_order_email", emailed)
    assert await scheduled_delivery.ScheduledDeliveryWorker(crm.factory).run_due() == 1
    assert emailed.await_count == 2
    assert not booklet.exists()


@pytest.mark.asyncio
async def test_disk_warning_threshold_settings_default_and_owner_only(crm, tmp_path):
    crm.settings.storage_root = tmp_path
    settings_path = "/crm/api/storage/disk-warning"
    overview = "/crm/api/storage"
    default = await crm.client.get(overview, headers=signed())
    assert default.json()["disk_warning"] == {"enabled": True, "threshold_percent": 75}
    config = {"enabled": False, "threshold_percent": 82}
    assert (await crm.client.put(settings_path, json=config)).status_code == 401
    vip = signed(51, username="VipPerson")
    assert (await crm.client.put(settings_path, headers=vip, json=config)).status_code == 403
    for invalid in (True, 0, 100, "80", 80.0):
        reply = await crm.client.put(settings_path, headers=signed(), json={**config, "threshold_percent": invalid})
        assert reply.status_code == 422
    assert (await crm.client.put(settings_path, headers=signed(), json=config)).json() == config
    assert (await crm.client.get(overview, headers=signed())).json()["disk_warning"] == config


@pytest.mark.asyncio
async def test_admin_seasonal_looks_are_owner_only_and_persistent(crm):
    crm.settings.crm_vip_telegram_ids = (12,)
    path = "/crm/api/seasonal-looks"
    payload = {"code": "s_spring", "enabled": True, "title_ru": "🌸 Весна",
               "title_uk": "🌸 Весна", "title_en": "🌸 Spring",
               "direction": "Elegant pastel spring clothing and natural daylight.", "national": False,
               "starts_on": "2027-03-01", "ends_on": "2027-05-31", "repeat_yearly": True}
    assert (await crm.client.put(path, headers=signed(12), json=payload)).status_code == 403
    assert (await crm.client.put(path, json=payload)).status_code == 401
    assert (await crm.client.put(path, headers=signed(), json=payload)).status_code == 200
    settings = (await crm.client.get("/crm/api/settings", headers=signed())).json()
    assert any({key: row[key] for key in payload} == payload for row in settings["seasonal_looks"])
    payload["enabled"] = False
    assert (await crm.client.put(path, headers=signed(), json=payload)).status_code == 200
    settings = (await crm.client.get("/crm/api/settings", headers=signed())).json()
    assert any({key: row[key] for key in payload} == payload for row in settings["seasonal_looks"])
    assert (await crm.client.put(path, headers=signed(), json={**payload, "code": "original"})).status_code == 422

    # Date pairs must be complete and one-time periods ordered.
    assert (await crm.client.put(path, headers=signed(), json={**payload, "ends_on": None})).status_code == 422
    invalid = {**payload, "starts_on": "2027-05-31", "ends_on": "2027-03-01", "repeat_yearly": False}
    assert (await crm.client.put(path, headers=signed(), json=invalid)).status_code == 422
    expired = {**payload, "enabled": True, "starts_on": "2000-01-01", "ends_on": "2000-01-02", "repeat_yearly": False}
    assert (await crm.client.put(path, headers=signed(), json=expired)).status_code == 200
    rows = (await crm.client.get("/crm/api/settings", headers=signed())).json()["seasonal_looks"]
    assert next(row for row in rows if row["code"] == "s_spring")["available_now"] is False

    legacy = {key: value for key, value in expired.items() if key not in {"starts_on", "ends_on", "repeat_yearly"}}
    legacy["enabled"] = False
    assert (await crm.client.put(path, headers=signed(), json=legacy)).status_code == 200
    rows = (await crm.client.get("/crm/api/settings", headers=signed())).json()["seasonal_looks"]
    saved = next(row for row in rows if row["code"] == "s_spring")
    assert saved["starts_on"] == "2000-01-01" and saved["ends_on"] == "2000-01-02"
    assert not saved["available_now"] and not saved["enabled"]


@pytest.mark.asyncio
async def test_qr_login_is_browser_bound_owner_only_and_revocable(crm, monkeypatch):
    import base64
    from datetime import timedelta

    from app.crm.models import CRMQRChallenge, CRMTrustedSession
    from app.crm.qr_login import decide_challenge, digest, verification_code

    monkeypatch.setattr(router.ad_drafts, "live_bot_name", AsyncMock(return_value="ExampleOwnerBot"))
    page = await crm.client.get("/crm/login")
    assert page.status_code == 200 and "Получить QR-код" in page.text
    assert (await crm.client.get("/crm/api/session")).status_code == 401
    response = await crm.client.post("/crm/api/auth/qr/start", json={"remember": True, "target": "admin"})
    assert response.status_code == 200
    data = response.json()
    token = data["token"]
    assert data["link"] == f"https://t.me/ExampleOwnerBot?start=crmqr_{token}"
    assert data["code"] == verification_code(token) and data["expires_in"] == 180
    assert base64.b64decode(data["qr"].split(",", 1)[1]).startswith(b"\x89PNG")
    async with crm.factory() as session:
        challenge = await session.get(CRMQRChallenge, digest(token))
        assert challenge and challenge.approved_by is None
        assert await session.get(CRMQRChallenge, token) is None
    assert (await crm.client.post("/crm/api/auth/qr/poll", json={"token": token})).json() == {"status": "pending"}
    assert not await decide_challenge(crm.factory, token, 12, approve=True, owner_ids=(42,))
    assert await decide_challenge(crm.factory, token, 42, approve=True, owner_ids=(42,))
    assert not await decide_challenge(crm.factory, token, 42, approve=True, owner_ids=(42,))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test", trust_env=False) as other:
        assert (await other.post("/crm/api/auth/qr/poll", json={"token": token})).json() == {"status": "expired"}
        assert (await other.get("/crm/api/session")).status_code == 401
    assert (await crm.client.post("/crm/api/auth/qr/poll", json={"token": token})).json() == {
        "status": "approved", "target": "/admin/"}
    assert (await crm.client.post("/crm/api/auth/qr/poll", json={"token": token})).json() == {"status": "expired"}
    # No Telegram initData or password needed after refreshing/reopening browser.
    info = (await crm.client.get("/crm/api/session")).json()
    assert info["owner"] and info["actor"] == "telegram:42"
    assert (await crm.client.get("/crm/api/customers")).status_code == 200
    assert (await crm.client.get("/admin/", follow_redirects=False)).status_code == 200
    devices = (await crm.client.get("/crm/api/auth/devices")).json()["devices"]
    assert len(devices) == 1 and devices[0]["current"]
    async with crm.factory() as session:
        row = await session.get(CRMTrustedSession, devices[0]["id"])
        assert row.expires_at - row.created_at == timedelta(days=30)
        assert len(row.token_hash) == 64
    assert (await crm.client.post(f"/crm/api/auth/devices/{devices[0]['id']}/revoke")).status_code == 403
    out = await crm.client.post(f"/crm/api/auth/devices/{devices[0]['id']}/revoke",
                                headers={"X-CSRF-Token": info["csrf"]})
    assert out.json() == {"revoked": True, "current": True}
    assert (await crm.client.get("/crm/api/session")).status_code == 401


@pytest.mark.asyncio
async def test_qr_rejection_expiry_short_session_and_owner_removed(crm, monkeypatch):
    from datetime import timedelta

    from sqlalchemy import update

    from app.crm.models import CRMQRChallenge, CRMTrustedSession
    from app.crm.qr_login import decide_challenge, digest

    monkeypatch.setattr(router.ad_drafts, "live_bot_name", AsyncMock(return_value="ExampleOwnerBot"))
    async def start(client, remember=False):
        reply = await client.post("/crm/api/auth/qr/start", json={"remember": remember})
        assert reply.status_code == 200
        return reply.json()["token"]

    # Reject cross-site attempts before generating a database challenge.
    assert (await crm.client.post("/crm/api/auth/qr/start", json={}, headers={"Origin": "https://evil.example"})).status_code == 403
    token = await start(crm.client)
    assert await decide_challenge(crm.factory, token, 42, approve=False, owner_ids=(42,))
    assert (await crm.client.post("/crm/api/auth/qr/poll", json={"token": token})).json() == {"status": "rejected"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test", trust_env=False) as client:
        token = await start(client)
        async with crm.factory() as session:
            await session.execute(update(CRMQRChallenge).where(CRMQRChallenge.token_hash == digest(token))
                                  .values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
            await session.commit()
        assert not await decide_challenge(crm.factory, token, 42, approve=True, owner_ids=(42,))
        assert (await client.post("/crm/api/auth/qr/poll", json={"token": token})).json() == {"status": "expired"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test", trust_env=False) as client:
        token = await start(client)
        assert await decide_challenge(crm.factory, token, 42, approve=True, owner_ids=(42,))
        assert (await client.post("/crm/api/auth/qr/poll", json={"token": token})).json()["status"] == "approved"
        device = (await client.get("/crm/api/auth/devices")).json()["devices"][0]
        async with crm.factory() as session:
            row = await session.get(CRMTrustedSession, device["id"])
            assert row.expires_at - row.created_at == timedelta(hours=8)
        # Removing allowlisted ID also invalidates a signed browser cookie.
        crm.settings.admin_telegram_ids = ()
        assert (await client.get("/crm/api/session")).status_code == 401


@pytest.mark.asyncio
async def test_qr_telegram_entry_demands_explicit_confirmation(crm, monkeypatch):
    from app.crm.qr_login import create_challenge, pending_challenge, verification_code

    token, _ = await create_challenge(crm.factory, label="Windows", remember=True)
    message = SimpleNamespace(from_user=SimpleNamespace(id=42), chat=SimpleNamespace(type="private"),
                              text=f"/start crmqr_{token}", answer=AsyncMock())
    await admin.crm_qr_entry(message)
    assert verification_code(token) in message.answer.await_args.args[0]
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][0].callback_data == f"crmqr:yes:{token}"
    assert await pending_challenge(crm.factory, token) is not None
    message.from_user.id = 12
    await admin.crm_qr_entry(message)
    assert "только владельцу" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_qr_approval_and_browser_claim_are_single_winner(crm):
    import asyncio

    from app.crm.qr_login import create_challenge, decide_challenge, poll_challenge

    token, secret = await create_challenge(crm.factory, label="Windows", remember=True)
    approvals = await asyncio.gather(
        *(decide_challenge(crm.factory, token, 42, approve=True, owner_ids=(42,)) for _ in range(2))
    )
    assert approvals.count(True) == 1
    results = await asyncio.gather(*(poll_challenge(crm.factory, token, secret, (42,)) for _ in range(2)))
    assert [status for status, _ in results].count("approved") == 1
    assert sum(device is not None for _, device in results) == 1
