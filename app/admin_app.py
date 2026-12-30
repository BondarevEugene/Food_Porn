"""Food_Porn administration: shared web login, SQLAdmin and Mini CRM."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from sqladmin import Admin, BaseView, ModelView, expose
from sqladmin.authentication import AuthenticationBackend
from starlette.middleware.sessions import SessionMiddleware

from app.config import get_settings
from app.crm import menu_archive_auto
from app.crm.models import initialize_schema
from app.crm.omni_attention import router as omni_attention_router
from app.crm.omni_finance import router as omni_finance_router
from app.crm.omni_management import router as omni_management_router
from app.crm.omni_marketing import router as omni_marketing_router
from app.crm.omni_order_economics import router as omni_order_economics_router
from app.crm.omni_order_quality import router as omni_order_quality_router
from app.crm.omni_stars import router as omni_stars_router
from app.crm.qr_login import revoke_device
from app.crm.router import router as crm_router
from app.crm.security import qr_session_identity
from app.crm.service import load_runtime_settings
from app.database.models import AppSetting, Customer, Menu, WallpaperOrder
from app.database.session import async_session_maker, engine
from app.little_legend.router import initialize_schema as initialize_little_legend_schema
from src.billing.models import Account, Transaction
from src.orchestrator.models import ServiceInstance

settings = get_settings()
# Prefer an independent stable secret from .env. When absent, derive a
# distinct signing key from the already-secret Telegram bot token so a routine
# server restart does not log every CRM user out.
SESSION_SECRET = (
    settings.admin_session_secret.get_secret_value()
    or (
        hashlib.sha256(
            ("food-porn-crm-session-v1:" + settings.bot_token).encode()
        ).hexdigest()
        if settings.bot_token else secrets.token_urlsafe(48)
    )
)


class AdminAuth(AuthenticationBackend):
    async def login(self, request) -> bool:
        values = await request.form()
        username, password = values.get("username"), values.get("password")
        configured = get_settings()
        expected_password = configured.admin_password.get_secret_value()
        if not expected_password or not isinstance(username, str) or not isinstance(password, str):
            return False
        if hmac.compare_digest(
            username.encode(), (configured.admin_username or "admin").encode()
        ) and hmac.compare_digest(password.encode(), expected_password.encode()):
            request.session.clear()
            request.session.update(
                admin_authenticated=True, admin_login_at=int(time.time()),
                crm_csrf=secrets.token_urlsafe(32),
            )
            return True
        return False

    async def logout(self, request) -> bool:
        identity = await qr_session_identity(request, get_settings(), async_session_maker)
        if identity:
            await revoke_device(async_session_maker, owner_id=identity["id"],
                                token=request.session.get("crm_qr_device"))
        request.session.clear()
        return True

    async def authenticate(self, request) -> bool:
        if await qr_session_identity(request, get_settings(), async_session_maker):
            return True
        issued = request.session.get("admin_login_at")
        return (
            request.session.get("admin_authenticated") is True
            and type(issued) is int
            and 0 <= time.time() - issued < 8 * 3600
        )


class CRMLink(BaseView):
    name = "Mini CRM · Обзор и управление"
    icon = "fa-solid fa-chart-line"

    @expose("/mini-crm", methods=["GET"])
    async def crm(self, request):
        return RedirectResponse("/crm")


class CustomerAdmin(ModelView, model=Customer):
    name = "Клиент"
    name_plural = "Клиенты"
    icon = "fa-solid fa-users"
    column_list = [
        Customer.id,
        Customer.name,
        Customer.telegram_user_id,
        Customer.phone,
        Customer.language,
        Customer.city,
    ]
    column_searchable_list = [Customer.name, Customer.phone]
    column_sortable_list = [Customer.created_at]
    can_create = can_edit = can_delete = False
    can_export = True


class MenuAdmin(ModelView, model=Menu):
    name = "Меню"
    name_plural = "Заказы меню"
    icon = "fa-solid fa-utensils"
    column_list = [
        Menu.id,
        Menu.customer_id,
        Menu.status,
        Menu.is_paid,
        Menu.price_amount,
        Menu.stars_amount,
        Menu.payment_system,
        Menu.created_at,
    ]
    column_sortable_list = [Menu.created_at, Menu.status]
    column_default_sort = ("created_at", True)
    can_create = can_edit = can_delete = False
    can_export = True


class GiftAdmin(ModelView, model=WallpaperOrder):
    name = "Подарок"
    name_plural = "Карты желаний"
    icon = "fa-solid fa-gift"
    column_list = [
        WallpaperOrder.id,
        WallpaperOrder.telegram_user_id,
        WallpaperOrder.amount,
        WallpaperOrder.stars_amount,
        WallpaperOrder.paid,
        WallpaperOrder.payment_system,
        WallpaperOrder.created_at,
    ]
    column_sortable_list = [WallpaperOrder.created_at]
    can_create = can_edit = can_delete = False
    can_export = True


class AccountAdmin(ModelView, model=Account):
    name = "Счёт"
    name_plural = "Ledger · Балансы"
    icon = "fa-solid fa-wallet"
    column_list = [Account.id, Account.owner_id, Account.available_balance, Account.held_balance]
    column_searchable_list = [Account.owner_id]
    can_create = can_edit = can_delete = False


class TransactionAdmin(ModelView, model=Transaction):
    name = "Транзакция"
    name_plural = "Ledger · Транзакции"
    icon = "fa-solid fa-receipt"
    column_list = [
        Transaction.id,
        Transaction.account_id,
        Transaction.type,
        Transaction.amount,
        Transaction.reference_id,
        Transaction.created_at,
    ]
    column_sortable_list = [Transaction.created_at]
    column_searchable_list = [Transaction.reference_id]
    can_create = can_edit = can_delete = False
    can_export = True


class AppSettingAdmin(ModelView, model=AppSetting):
    name = "Параметр"
    name_plural = "Параметры · просмотр"
    column_list = [AppSetting.key, AppSetting.value, AppSetting.description]
    can_create = can_edit = can_delete = False


class ServiceInstanceAdmin(ModelView, model=ServiceInstance):
    name_plural = "Сервисы"
    column_list = [
        ServiceInstance.id,
        ServiceInstance.name,
        ServiceInstance.service_type,
        ServiceInstance.status,
    ]
    can_create = can_edit = can_delete = False


@asynccontextmanager
async def application_lifespan(_app):
    await initialize_schema(engine)
    await initialize_little_legend_schema()
    # The orchestrator has separate metadata; provision only its registry table.
    # Existing tables and data are left untouched.
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: ServiceInstance.__table__.create(
                sync_connection, checkfirst=True
            )
        )
    # Separate billing registry: create only the tables SQLAdmin exposes.
    # Keep existing balances and transaction records unchanged.
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: Account.__table__.create(
                sync_connection, checkfirst=True
            )
        )
        await connection.run_sync(
            lambda sync_connection: Transaction.__table__.create(
                sync_connection, checkfirst=True
            )
        )
    await load_runtime_settings(async_session_maker)
    async with menu_archive_auto.worker(async_session_maker, settings.storage_root):
        yield


app = FastAPI(title="Food_Porn Mini CRM", version="3.1", lifespan=application_lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    same_site="lax",
    https_only=settings.app_env == "production",
    # QR trusted sessions are server-revocable and have a fixed 30-day expiry;
    # legacy Telegram and password sessions keep their shorter server TTLs.
    max_age=30 * 24 * 3600,
)
app.include_router(crm_router)
app.include_router(omni_finance_router)
app.include_router(omni_stars_router)
app.include_router(omni_attention_router)
app.include_router(omni_management_router)
app.include_router(omni_marketing_router)
app.include_router(omni_order_economics_router)
app.include_router(omni_order_quality_router)
auth_backend = AdminAuth(secret_key=SESSION_SECRET)
# The parent app owns the session, shared by /admin and /crm.
auth_backend.middlewares = []
admin = Admin(
    app=app, engine=engine, authentication_backend=auth_backend, title="Food_Porn · Administration"
)
for view in (
    CRMLink,
    CustomerAdmin,
    MenuAdmin,
    GiftAdmin,
    AccountAdmin,
    TransactionAdmin,
    AppSettingAdmin,
    ServiceInstanceAdmin,
):
    admin.add_view(view)


@app.get("/api/dashboard", include_in_schema=False)
async def dashboard_redirect():
    return RedirectResponse("/crm")


@app.middleware("http")
async def crm_response_headers(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith(("/crm", "/miniapp/api/admin", "/internal/omni/v1/")):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
    return response
