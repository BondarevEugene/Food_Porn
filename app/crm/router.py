"""Authenticated CRM API and a public shell containing no customer data."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import secrets
import shutil
from datetime import UTC, date, datetime
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import qrcode
from aiogram.types import InputMediaDocument
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

import app.crm.menu_archive_read as menu_archive_read
from app.config import get_settings
from app.crm import (
    ad_drafts,
    expense_policy,
    finance_export,
    finance_periods,
    finance_plans,
    integrations,
    legacy_menu_cleanup,
    local_storage,
    menu_archive,
    menu_archive_auto,
    menu_archive_evict,
    menu_operations,
    omni_attention,
    openai_balance,
    profitability,
    r2_book_inventory,
    r2_storage,
    service,
    storage_artifacts,
    storage_audit,
    storage_connections,
    storage_preflight,
    storage_reconciliation,
    system_status,
    tax_calculator,
)
from app.crm.login_tickets import consume_crm_login_ticket
from app.crm.models import (
    AdDraft,
    Audit,
    CRMTrustedSession,
    CustomerNote,
    Expense,
    Integration,
    TaxPayment,
)
from app.crm.qr_login import (
    create_challenge,
    device_label,
    poll_challenge,
    revoke_device,
    verification_code,
)
from app.crm.security import (
    _crm_session_identity,
    crm_identity,
    decrypt_credentials,
    encrypt_credentials,
    require_owner,
)
from app.database.models import AppSetting, Customer, MenuStatus, WallpaperOrder
from app.database.repositories import MenuRepository
from app.database.session import async_session_maker
from app.little_legend.retention_alert_state import alert_delivery_status
from app.little_legend.retention_history import recent_retention_runs
from app.services.factory_monitor import DiskAlertPolicy, disk_alert_policy, save_disk_alert_policy
from app.services.gift_cleanup import cleanup_scratch
from app.services.menu_delivery import telegram_document
from app.services.payment import PaymentService
from app.services.product_catalog import catalog_rows
from app.services.seasonal_looks import SeasonalLook, seasonal_catalog, store_seasonal
from app.services.settings_service import PRODUCT_KEYS, PRODUCT_MODES, product_modes

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/crm", tags=["Mini CRM"])
STATIC = Path(__file__).with_name("static")
Identity = Annotated[dict, Depends(crm_identity)]
Days = Annotated[int, Query(ge=1, le=365)]
Page = Annotated[int, Query(ge=1, le=100000)]
Search = Annotated[str, Query(max_length=100)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingsUpdate(Payload):
    values: dict[str, str | int | float]


class VIPUpdate(Payload):
    names: list[str] = Field(max_length=100)


class NoteUpdate(Payload):
    note: str = Field(max_length=4000)


class ExpenseCreate(Payload):
    amount: Decimal = Field(gt=0, le=10000000, max_digits=12, decimal_places=2)
    currency: Literal["UAH", "USD", "EUR"] = "UAH"
    category: str = Field(min_length=1, max_length=30, pattern=r"^[a-z0-9_]+$")
    product: Literal["all", "menu", "gift", "little_legend"] = "all"
    allocation: Literal["none", "revenue", "orders", "equal", "manual"] = "none"
    weights: dict[str, Decimal] = Field(default_factory=dict)
    description: str = Field(min_length=1, max_length=500)
    occurred_on: date
    request_id: UUID


class VoidExpense(Payload):
    reason: str = Field(min_length=3, max_length=500)


class IntegrationUpdate(Payload):
    enabled: bool = False
    config: dict[str, str]
    credentials: dict[str, str] = Field(default_factory=dict)
    clear_credentials: bool = False


_ENTRY_HEADERS = {
    "Cache-Control": "no-store, private",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "Content-Security-Policy": "default-src 'none'; base-uri 'none'; form-action 'self'; style-src 'unsafe-inline'",
}


def _crm_entry_page(message: str, *, confirm: bool = False) -> HTMLResponse:
    # The form deliberately posts to the current URL without echoing the ticket.
    # Link previews may GET the page but must not spend the one-use ticket.
    button = '<form method="post"><button type="submit">Войти в Mini CRM</button></form>' if confirm else ""
    return HTMLResponse(
        '<!doctype html><html lang="ru"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Mini CRM</title><style>'
        'body{font:18px system-ui;margin:0;padding:24px;background:#15191d;color:#f2f4f6}'
        'main{max-width:420px;margin:8vh auto}button{font:inherit;padding:14px 22px;'
        'border:0;border-radius:12px;background:#c4eddb;color:#15251d}'
        '</style><main><h1>Mini CRM</h1>'
        f'<p>{escape(message)}</p>{button}</main></html>',
        status_code=200 if confirm else 401,
        headers=_ENTRY_HEADERS,
    )



class QRStart(Payload):
    remember: bool = True
    target: Literal["crm", "admin"] = "crm"


class QRPoll(Payload):
    token: str = Field(min_length=32, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")


def _qr_origin(request: Request) -> None:
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Откройте вход на сайте Food_Porn.")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.url.netloc:
        raise HTTPException(403, "Откройте вход на сайте Food_Porn.")


@router.get("/login", include_in_schema=False)
async def qr_login_page():
    return FileResponse(STATIC / "crm-login.html", headers={
        "Cache-Control": "no-store, private", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'self'",
    })


@router.post("/api/auth/qr/start")
async def qr_start(payload: QRStart, request: Request, response: Response):
    _qr_origin(request)
    response.headers["Cache-Control"] = "no-store"
    now = int(datetime.now(UTC).timestamp())
    last = request.session.get("crm_qr_started_at")
    if type(last) is int and 0 <= now - last < 5:
        raise HTTPException(429, "Подождите несколько секунд.")
    username = await ad_drafts.live_bot_name(request.app.state)
    if not username:
        raise HTTPException(503, "Telegram-бот временно недоступен. Повторите попытку.")
    try:
        token, secret = await create_challenge(
            async_session_maker, label=device_label(request.headers.get("user-agent", "")), remember=payload.remember,
        )
    except ValueError as exc:
        raise HTTPException(429, "Слишком много запросов. Попробуйте позже.") from exc
    request.session.update(crm_qr_token=token, crm_qr_browser=secret,
                           crm_qr_started_at=now, crm_qr_target=payload.target)
    link = f"https://t.me/{username}?start=crmqr_{token}"
    buffer = BytesIO()
    qrcode.make(link).save(buffer, format="PNG")
    return {"token": token, "link": link, "code": verification_code(token),
            "qr": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
            "expires_in": 180}


@router.post("/api/auth/qr/poll")
async def qr_poll(payload: QRPoll, request: Request, response: Response):
    _qr_origin(request)
    response.headers["Cache-Control"] = "no-store"
    token, secret = request.session.get("crm_qr_token"), request.session.get("crm_qr_browser")
    if not isinstance(token, str) or not isinstance(secret, str) or not secrets.compare_digest(token, payload.token):
        return {"status": "expired"}
    status, device = await poll_challenge(async_session_maker, token, secret, get_settings().admin_telegram_ids)
    if device:
        target = "/admin/" if request.session.get("crm_qr_target") == "admin" else "/crm"
        # Replace a prior password/Telegram identity. Nothing in the QR URL
        # grants access; only this browser cookie receives the new credential.
        request.session.clear()
        request.session.update(crm_qr_device=device, crm_csrf=secrets.token_urlsafe(32))
        return {"status": status, "target": target}
    return {"status": status}


@router.post("/api/auth/logout")
async def qr_logout(request: Request, identity: Identity):
    token = request.session.get("crm_qr_device")
    if isinstance(token, str) and identity.get("qr_device"):
        await revoke_device(async_session_maker, owner_id=identity["id"], token=token)
    request.session.clear()
    return {"ok": True}


@router.get("/api/auth/devices")
async def qr_devices(identity: Identity):
    require_owner(identity)
    if type(identity.get("id")) is not int:
        return {"devices": []}
    async with async_session_maker() as session:
        rows = (await session.scalars(select(CRMTrustedSession).where(
            CRMTrustedSession.telegram_user_id == identity["id"],
            CRMTrustedSession.revoked_at.is_(None), CRMTrustedSession.expires_at > datetime.now(UTC),
        ).order_by(CRMTrustedSession.created_at.desc()))).all()
    return {"devices": [{"id": row.id, "label": row.device_label, "created_at": row.created_at,
                          "expires_at": row.expires_at, "current": row.id == identity.get("qr_device")}
                         for row in rows]}


@router.post("/api/auth/devices/{device_id}/revoke")
async def qr_revoke(device_id: UUID, identity: Identity, request: Request):
    require_owner(identity)
    if type(identity.get("id")) is not int:
        raise HTTPException(403, "Войдите через Telegram для управления своими устройствами.")
    count = await revoke_device(async_session_maker, owner_id=identity["id"], device_id=str(device_id))
    if identity.get("qr_device") == str(device_id):
        request.session.clear()
    return {"revoked": bool(count), "current": identity.get("qr_device") == str(device_id)}


@router.get("/entry/{ticket}", include_in_schema=False)
async def crm_telegram_entry_confirmation():
    """Show the same inert confirmation page for any ticket."""
    return _crm_entry_page("Подтвердите вход по ссылке из Telegram.", confirm=True)


@router.post("/entry/{ticket}", include_in_schema=False)
async def crm_telegram_entry(ticket: str, request: Request, view: Literal["payments", "menu"] | None = None):
    """Establish a signed CRM session after explicit confirmation."""
    target = f"/crm#recovery-{view}" if view else "/crm"
    telegram_id = await consume_crm_login_ticket(async_session_maker, ticket)
    if telegram_id is None:
        if _crm_session_identity(request, get_settings()) is not None:
            return RedirectResponse(target, status_code=303, headers=_ENTRY_HEADERS)
        return _crm_entry_page("Ссылка устарела. Вернитесь в бот и откройте Mini CRM заново через /admin.")
    request.session.pop("admin_authenticated", None)
    request.session.pop("admin_login_at", None)
    request.session.pop("crm_qr_device", None)
    request.session["crm_telegram_id"] = telegram_id
    request.session["crm_telegram_issued"] = int(datetime.now(UTC).timestamp())
    request.session["crm_csrf"] = secrets.token_urlsafe(32)
    return RedirectResponse(
        target, status_code=303,
        headers={
            "Cache-Control": "no-store, private",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.get("", include_in_schema=False)
@router.get("/", include_in_schema=False)
async def crm_page():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@router.get("/static/{filename}", include_in_schema=False)
async def crm_asset(filename: str):
    if filename not in {"crm.css", "crm.js", "crm-login.js"}:
        raise HTTPException(404)
    return FileResponse(STATIC / filename, headers={"Cache-Control": "no-store"})


@router.get("/api/session")
async def session_info(request: Request, identity: Identity):
    csrf = request.session.setdefault("crm_csrf", secrets.token_urlsafe(32))
    return {
        "actor": identity["actor"],
        "name": identity.get("first_name", "Администратор"),
        "owner": identity["owner"],
        "csrf": csrf,
    }


@router.get("/api/system")
async def system_overview(request: Request, response: Response, identity: Identity):
    require_owner(identity)
    response.headers["Cache-Control"] = "private, no-store"
    return await system_status.snapshot(get_settings(), request.app.state, async_session_maker)


@router.get("/api/storage")
async def storage_overview(identity: Identity):
    """Disk capacity and safe scratch preview; no customer files exposed."""
    require_owner(identity)
    root = get_settings().storage_root.resolve()
    total, used, free = shutil.disk_usage(root)
    preview = cleanup_scratch(root, max_age_hours=24, dry_run=True)
    async with async_session_maker() as session:
        enabled, days = await menu_archive_auto.policy(session)
        release_since = await menu_archive_evict.opt_in_since(session)
        warning = await disk_alert_policy(session)
    return {
        "disk_warning": {"enabled": warning.enabled, "threshold_percent": warning.threshold_percent},
        "archive_disk_release": enabled and release_since is not None,
        "archive_auto": {"enabled": enabled, "days": days, "configured": menu_archive.configured()},
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "percent": round(used * 100 / total) if total else 100,
        "scratch": {
            "examined": preview.examined,
            "eligible": preview.deleted,
            "reclaimable_bytes": preview.reclaimed_bytes,
            "minimum_age_hours": 24,
        },
        "note": "Disk usage includes the whole filesystem, not just Food_Porn files.",
    }


class DiskWarningPolicy(Payload):
    enabled: Annotated[bool, Field(strict=True)]
    threshold_percent: Annotated[int, Field(strict=True, ge=1, le=99)]


@router.put("/api/storage/disk-warning")
async def update_disk_warning(payload: DiskWarningPolicy, identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        await save_disk_alert_policy(session, DiskAlertPolicy(payload.enabled, payload.threshold_percent))
        service.audit(session, identity["actor"], "storage.disk.warning_policy", payload.model_dump())
        await session.commit()
    return payload


class MenuArchivePolicy(Payload):
    enabled: Annotated[bool, Field(strict=True)]
    days: Annotated[int, Field(strict=True, ge=1, le=menu_archive_auto.MAX_DAYS)]


@router.put("/api/storage/menu-archive-policy")
async def update_menu_archive_policy(payload: MenuArchivePolicy, identity: Identity):
    require_owner(identity)
    connected = menu_archive.configured()
    if payload.enabled and not connected:
        raise HTTPException(409, "Сначала подключите архив R2.")
    async with async_session_maker() as session:
        if not payload.enabled:
            await menu_archive_evict.set_opt_in(session, False)
        await menu_archive_auto.save_policy(session, payload.enabled, payload.days)
        service.audit(session, identity["actor"], "storage.menu.archive_policy", payload.model_dump())
        await session.commit()
    return {**payload.model_dump(), "configured": connected}


class MenuArchiveDiskRelease(Payload):
    enabled: Annotated[bool, Field(strict=True)]
    confirmation: Literal["ОСВОБОЖДАТЬ ДИСК"] | None = None


@router.put("/api/storage/menu-archive-disk-release")
async def update_menu_archive_disk_release(payload: MenuArchiveDiskRelease, identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        enabled, _ = await menu_archive_auto.policy(session)
        if payload.enabled:
            if payload.confirmation != "ОСВОБОЖДАТЬ ДИСК":
                raise HTTPException(422, "Подтвердите перенос без локальной копии.")
            if not enabled or not menu_archive.configured() or not local_storage.supports_delete():
                raise HTTPException(409, "Сначала включите автоматическое копирование в R2.")
        await menu_archive_evict.set_opt_in(session, payload.enabled)
        service.audit(session, identity["actor"], "storage.menu.archive_disk_release", {
            "enabled": payload.enabled,
        })
        await session.commit()
    return {"enabled": payload.enabled}


@router.get("/api/storage/local")
async def local_storage_inventory(
    identity: Identity, page: Page = 1, search: Search = "",
    category: Literal["all", "menu", "gift", "shared"] = "all",
    sort: Literal["size", "date", "oldest"] = "size",
):
    require_owner(identity)
    try:
        result = await asyncio.to_thread(
            local_storage.inventory, get_settings().storage_root,
            page=page, search=search, category=category, sort=sort,
        )
    except OSError as exc:
        raise HTTPException(503, "Локальные файлы Railway временно недоступны") from exc

    result["archive"] = {"status": "restore_unverified", "verified_files": 0}
    for item in result["items"]:
        if local_storage.is_menu_document(item["path"]):
            # Food_Porn delivery currently reads this local path. An R2 listing,
            # matching name or stored Telegram message is not a verified restore.
            item["archive_status"] = "restore_unverified"
            item["delete_revision"] = None
    return result


class LocalPrintTarget(Payload):
    path: str = Field(max_length=128)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class LocalPrintDelete(LocalPrintTarget):
    confirmation: Literal["УДАЛИТЬ"]


class LocalPrintBulkDelete(Payload):
    files: list[LocalPrintTarget] = Field(min_length=1, max_length=30)
    confirmation: Literal["УДАЛИТЬ"]


@router.post("/api/storage/local/delete")
async def delete_local_print(payload: LocalPrintDelete, identity: Identity):
    require_owner(identity)
    if local_storage.print_pdf_order(payload.path) is None:
        raise HTTPException(423, "Выбранный файл не является итоговым PDF меню.")
    raise HTTPException(423, _PDF_RESTORE_UNVERIFIED)


@router.post("/api/storage/local/delete-bulk")
async def delete_local_print_bulk(payload: LocalPrintBulkDelete, identity: Identity):
    require_owner(identity)
    if len({file.path for file in payload.files}) != len(payload.files):
        raise HTTPException(422, "Повторяющийся файл. Обновите список.")
    if any(local_storage.print_pdf_order(file.path) is None for file in payload.files):
        raise HTTPException(423, "В выборке есть файлы, которые не являются печатными PDF")
    return {
        "deleted": 0, "reclaimed_bytes": 0,
        "skipped": [{"path": file.path, "reason": _PDF_RESTORE_UNVERIFIED} for file in payload.files],
    }


_PDF_RESTORE_UNVERIFIED = "Удаление заблокировано: восстановление этого PDF из архива не проверено."


class R2DeleteRequest(BaseModel):
    provider: Literal["release", "illustrations"]
    keys: list[str] = Field(min_length=1, max_length=100)
    confirmation: Literal["DELETE SELECTED R2 OBJECTS"]


class StorageConnection(Payload):
    bot_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    name: str = Field(min_length=1, max_length=60)
    prefix: str = Field(min_length=2, max_length=100)
    endpoint_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,99}$")
    bucket_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,99}$")
    region_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,99}$")
    access_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,99}$")
    secret_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,99}$")


class StorageConnectionsUpdate(Payload):
    connections: list[StorageConnection] = Field(max_length=30)


class LegacyMenuCleanupRequest(Payload):
    manifest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    confirmation: Literal["УДАЛИТЬ СТАРЫЕ ФАЙЛЫ"]


@router.get("/api/storage/legacy-menu-cleanup")
async def legacy_menu_cleanup_preview(identity: Identity):
    require_owner(identity)
    root = get_settings().storage_root
    try:
        async with async_session_maker() as session:
            protected, linked = await legacy_menu_cleanup.protected_orders_and_files(session, root)
        return legacy_menu_cleanup.preview(
            await asyncio.to_thread(legacy_menu_cleanup.candidates, root, protected, linked),
        )
    except (legacy_menu_cleanup.CleanupUnavailable, OSError) as exc:
        raise HTTPException(409, "Не удалось безопасно проверить старые файлы.") from exc


@router.post("/api/storage/legacy-menu-cleanup")
async def legacy_menu_cleanup_apply(payload: LegacyMenuCleanupRequest, identity: Identity):
    require_owner(identity)
    root = get_settings().storage_root
    try:
        async with async_session_maker() as session:
            protected, linked = await legacy_menu_cleanup.protected_orders_and_files(session, root, lock=True)
            rows = await asyncio.to_thread(legacy_menu_cleanup.candidates, root, protected, linked)
            if legacy_menu_cleanup.preview(rows)["manifest"] != payload.manifest:
                raise HTTPException(409, "Список изменился. Проверьте его заново.")
            result = legacy_menu_cleanup.remove_batch(root, rows)
            service.audit(session, identity["actor"], "storage.menu.legacy_cleanup", result)
            await session.commit()
        return result
    except (legacy_menu_cleanup.CleanupUnavailable, OSError) as exc:
        raise HTTPException(409, "Не удалось безопасно завершить очистку. Обновите список.") from exc


@router.get("/api/storage/connections")
async def storage_connections_list(identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        entries = await storage_connections.load(session)
    return {"connections": entries, "source": "Neon", "secrets_stored": False}


@router.put("/api/storage/connections")
async def storage_connections_update(
    payload: StorageConnectionsUpdate, identity: Identity,
):
    require_owner(identity)
    entries = [entry.model_dump() for entry in payload.connections]
    try:
        storage_connections.validate(entries)
        # Validate the combined live configuration before committing.
        r2_storage.configured_targets(stored_connections=entries)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    async with async_session_maker() as session:
        await storage_connections.save(session, entries)
        service.audit(session, identity["actor"], "storage.connections.update", {
            "count": len(entries),
            "bots": sorted({entry["bot_id"] for entry in entries}),
        })
        await session.commit()
    return {"ok": True, "connections": entries}


@router.get("/api/storage/r2")
async def r2_storage_inventory(identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        entries = await storage_connections.load(session)
    result = r2_storage.inventory(stored_connections=entries)
    readable = [
        provider for provider in result["providers"]
        if provider["status"] in {"ok", "partial"} and provider["bot_id"] == "little_legend"
    ]
    try:
        result.update(await r2_book_inventory.associate_books(readable))
        result["book_index_status"] = "ok"
    except Exception:
        # Keep cloud connection diagnostics available when Neon is unavailable.
        result["books"] = []
        result["book_index_status"] = "error"
        result["deletion_enabled"] = False
        result["deletion_notice"] = "Связь файлов с книгами временно недоступна."
    return result


class R2PreflightRequest(BaseModel):
    bot_id: str = Field(min_length=2, max_length=40)
    provider: str = Field(min_length=1, max_length=60)
    keys: list[str] = Field(min_length=1, max_length=100)


@router.post("/api/storage/r2/preflight")
async def r2_storage_preflight(payload: R2PreflightRequest, identity: Identity):
    """Owner-only read-only check. Never authorizes deletion."""
    require_owner(identity)
    async with async_session_maker() as session:
        entries = await storage_connections.load(session)
    inventory = r2_storage.inventory(stored_connections=entries)
    if inventory["status"] != "ok":
        raise HTTPException(409, "Инвентаризация облака неполная")
    if payload.bot_id == "little_legend":
        try:
            inventory.update(await r2_book_inventory.associate_books(
                [p for p in inventory["providers"] if p["bot_id"] == payload.bot_id]
            ))
        except Exception as exc:
            raise HTTPException(503, "Связь файлов с книгами недоступна") from exc
    try:
        result = storage_preflight.inspect_selection(
            inventory, bot_id=payload.bot_id,
            provider=payload.provider, keys=payload.keys,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    details = storage_audit.summarize_check(
        bot_id=payload.bot_id, provider=payload.provider, keys=payload.keys,
        outcome="protected", total_bytes=result["total_bytes"],
        secret=get_settings().crm_encryption_key.get_secret_value(),
    )
    async with async_session_maker() as session:
        service.audit(session, identity["actor"], storage_audit.ACTION, details)
        await session.commit()
    return result


@router.get("/api/storage/r2/reconcile")
async def r2_storage_reconcile(identity: Identity):
    """Owner-only read-only comparison; no mutation or deletion."""
    require_owner(identity)
    async with async_session_maker() as session:
        entries = await storage_connections.load(session)
        registry = await storage_reconciliation.registry_snapshot(session)
    inventory = r2_storage.inventory(stored_connections=entries)
    return storage_reconciliation.reconcile(inventory, registry)


@router.get("/api/storage/artifacts")
async def storage_order_artifacts(
    identity: Identity,
    bot_id: str = Query(min_length=2, max_length=40),
    order_type: str = Query(min_length=1, max_length=40),
    order_id: str = Query(min_length=1, max_length=100),
):
    """Owner-only metadata registry. Never exposes presigned object URLs."""
    require_owner(identity)
    async with async_session_maker() as session:
        rows = await storage_artifacts.order_artifacts(
            session, bot_id=bot_id, order_type=order_type, order_id=order_id,
        )
    return {"items": [
        {
            "id": row["id"], "bot_id": row["bot_id"],
            "connection": row["connection"], "bucket": row["bucket"],
            "object_key": row["object_key"], "kind": row["kind"],
            "bytes": row["bytes"], "state": row["state"],
            "retention_hold": row["retention_hold"],
            "registered_at": row["registered_at"].isoformat(),
        }
        for row in rows
    ]}


@router.get("/api/storage/r2/preflight/history")
async def r2_preflight_history(identity: Identity, limit: int = Query(30, ge=1, le=100)):
    """Owner-only history of completed non-destructive storage checks."""
    require_owner(identity)
    async with async_session_maker() as session:
        return {"items": await storage_audit.history(session, limit=limit)}


@router.post("/api/storage/r2/delete")
async def r2_storage_delete(payload: R2DeleteRequest, identity: Identity):
    """Fail closed: no destructive operation without durable order protection."""
    require_owner(identity)
    raise HTTPException(
        423, "Удаление временно заблокировано: нужна проверка связей с заказами",
    )


@router.post("/api/storage/cleanup")
async def storage_cleanup(identity: Identity):
    """Only old disposable gift_scratch files; never uploads or paid outputs."""
    require_owner(identity)
    root = get_settings().storage_root.resolve()
    result = cleanup_scratch(root, max_age_hours=24, dry_run=False)
    return {
        "deleted": result.deleted,
        "reclaimed_bytes": result.reclaimed_bytes,
        "examined": result.examined,
    }


@router.get("/api/dashboard")
async def dashboard(identity: Identity, days: Days = 30):
    async with async_session_maker() as session:
        return await service.dashboard(session, days)


@router.get("/api/finance/calendar")
async def calendar_finance(
    identity: Identity,
    period: Literal["month", "quarter", "half", "year"] = "month",
    year: int = Query(ge=2000, le=2100),
    index: int = Query(ge=1, le=12),
):
    try:
        async with async_session_maker() as session:
            return await service.calendar_finance(session, period, year, index)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


TaxYear = Annotated[int, Query(ge=2000, le=2100)]
TaxRate = Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]
TaxAmount = Annotated[Decimal, Field(gt=0, le=100_000_000, decimal_places=2)]


class TaxPeriod(Payload):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)

    def month_date(self) -> date:
        return date(self.year, self.month, 1)


class TaxRateUpdate(TaxPeriod):
    rate_pct: TaxRate | None


class TaxPaymentCreate(TaxPeriod):
    request_id: UUID
    amount_uah: TaxAmount
    paid_on: date
    note: str = Field(default="", max_length=160)


class TaxPaymentReversal(Payload):
    request_id: UUID
    reason: str = Field(min_length=3, max_length=160)


@router.get("/api/finance/tax")
async def tax_report(identity: Identity, year: TaxYear):
    require_owner(identity)
    async with async_session_maker() as session:
        return await tax_calculator.year_report(session, year)


@router.put("/api/finance/tax/rate")
async def update_tax_rate(payload: TaxRateUpdate, identity: Identity):
    require_owner(identity)
    month = payload.month_date()
    if month > tax_calculator.first_of_month(tax_calculator.today_local()):
        raise HTTPException(422, "Ставку можно задать для текущего или прошлого месяца")
    async with async_session_maker() as session:
        await tax_calculator.save_rate(session, month, payload.rate_pct, identity["actor"])
        service.audit(session, identity["actor"], "finance.tax_rate", payload.model_dump(mode="json"))
        await session.commit()
    return {"ok": True}


async def store_tax_entry(session, actor: str, request_id: UUID, **fields):
    record_id = str(request_id)
    session.add(TaxPayment(id=record_id, created_by=actor, created_at=datetime.now(UTC), **fields))
    action = "finance.tax_payment_reversed" if fields["reverses_id"] else "finance.tax_payment"
    service.audit(session, actor, action, {"id": record_id, "month": fields["month"].isoformat()})
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        saved = await session.get(TaxPayment, record_id)
        if saved is None or any(getattr(saved, field) != value for field, value in fields.items()):
            raise HTTPException(409, "Запись уже изменена или запрос использован") from None
    return {"ok": True, "id": record_id}


@router.post("/api/finance/tax/payments")
async def create_tax_payment(payload: TaxPaymentCreate, identity: Identity):
    require_owner(identity)
    today = tax_calculator.today_local()
    month = payload.month_date()
    if month >= tax_calculator.first_of_month(today):
        raise HTTPException(422, "Оплаты можно записывать только за завершённые месяцы")
    if not date(2000, 1, 1) <= payload.paid_on <= today:
        raise HTTPException(422, "Проверьте фактическую дату оплаты")
    async with async_session_maker() as session:
        return await store_tax_entry(
            session, identity["actor"], payload.request_id, month=month, paid_on=payload.paid_on,
            amount_minor=int(payload.amount_uah * 100), note=payload.note.strip(), reverses_id=None,
        )


@router.post("/api/finance/tax/payments/{payment_id}/reverse")
async def reverse_tax_payment(payment_id: UUID, payload: TaxPaymentReversal, identity: Identity):
    require_owner(identity)
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise HTTPException(422, "Укажите причину корректировки")
    async with async_session_maker() as session:
        main = await session.get(TaxPayment, str(payment_id))
        if not main or main.reverses_id:
            raise HTTPException(404, "Исходная оплата не найдена")
        return await store_tax_entry(
            session, identity["actor"], payload.request_id, month=main.month, paid_on=main.paid_on,
            amount_minor=main.amount_minor, note=reason, reverses_id=main.id,
        )


class BalanceCheckpoint(Payload):
    balance: Decimal = Field(ge=0, le=10000000, decimal_places=2)
    date: date
    warning: Decimal = Field(gt=0, le=10000000, decimal_places=2)
    critical: Decimal = Field(ge=0, le=10000000, decimal_places=2)


class FinancePlan(Payload):
    id: UUID
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=30)
    amount: Decimal = Field(gt=0, le=10000000, decimal_places=2)
    currency: Literal["UAH", "USD", "EUR"] = "UAH"
    start: date
    end: date | None = None
    repeat: Literal["once", "monthly", "quarterly", "yearly"] = "monthly"
    active: bool = True


@router.get("/api/finance/budget")
async def finance_budget(identity: Identity, year: Annotated[int, Query(ge=2000, le=2100)]):
    require_owner(identity)
    async with async_session_maker() as session:
        return await finance_plans.budget_report(session, year)


@router.put("/api/finance/plans")
async def update_finance_plan(payload: FinancePlan, identity: Identity):
    require_owner(identity)
    if payload.end and payload.end < payload.start:
        raise HTTPException(422, "Дата окончания раньше начала")
    async with async_session_maker() as session:
        if not any(row["key"] == payload.category for row in await expense_policy.categories(session)):
            raise HTTPException(422, "Неизвестная категория")
        entry = payload.model_dump(mode="json")
        await finance_plans.save_plan(session, entry)
        service.audit(session, identity["actor"], "finance.plan", entry)
        await session.commit()
    return {"ok": True}


@router.get("/api/finance/export")
async def export_finance(identity: Identity, year: Annotated[int, Query(ge=2000, le=2100)]):
    require_owner(identity)
    async with async_session_maker() as session:
        report = await profitability.monthly_profitability(session, year)
        budget = await finance_plans.budget_report(session, year)
        service.audit(session, identity["actor"], "finance.export", {"year": year})
        await session.commit()
    return Response(
        finance_export.workbook_bytes(report, budget),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="foodporn_finance_{year}.xlsx"'},
    )


class BreakEvenInput(Payload):
    product: Literal["menu", "gift", "little_legend"]
    price: Decimal = Field(gt=0, le=10000000, decimal_places=2)
    variable_cost: Decimal = Field(ge=0, le=10000000, decimal_places=2)
    fixed_cost: Decimal = Field(ge=0, le=10000000, decimal_places=2)


class PeriodUpdate(Payload):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    closed: bool
    reason: str = Field(min_length=3, max_length=500)


@router.get("/api/finance/scenarios")
async def finance_scenarios(identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        return finance_periods.scenario_report(await finance_periods.scenarios(session))


@router.put("/api/finance/scenarios")
async def update_finance_scenario(payload: BreakEvenInput, identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        data = payload.model_dump(mode="json", exclude={"product"})
        await finance_periods.save_scenario(session, payload.product, data)
        service.audit(session, identity["actor"], "finance.scenario", payload.model_dump(mode="json"))
        await session.commit()
    return {"ok": True}


@router.put("/api/finance/period")
async def update_finance_period(payload: PeriodUpdate, identity: Identity):
    require_owner(identity)
    now = datetime.now(UTC)
    if (payload.year, payload.month) >= (now.year, now.month):
        raise HTTPException(422, "Закрывать можно только завершённые месяцы")
    async with async_session_maker() as session:
        current = await finance_periods.closed_period(session, payload.year, payload.month)
        if bool(current) == payload.closed:
            return {"ok": True}
        if payload.closed:
            report = await profitability.monthly_profitability(session, payload.year)
            snapshot = next(row for row in report["months"] if row["month"] == payload.month)
            await finance_periods.save_period(session, payload.year, payload.month, {
                "report": snapshot, "actor": identity["actor"], "closed_at": now.isoformat(),
                "reason": payload.reason,
            })
        else:
            await finance_periods.save_period(session, payload.year, payload.month, None)
        service.audit(session, identity["actor"], "finance.period", payload.model_dump(mode="json"))
        await session.commit()
    return {"ok": True}


@router.get("/api/finance/lifetime")
async def finance_lifetime(identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        return await profitability.lifetime_profitability(session)


@router.get("/api/finance/profitability")
async def finance_profitability(identity: Identity, year: Annotated[int, Query(ge=2000, le=2100)]):
    require_owner(identity)
    async with async_session_maker() as session:
        return await profitability.monthly_profitability(session, year)


@router.get("/api/openai-balance")
async def openai_balance_report(request: Request, identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        return await openai_balance.balance_report(session, getattr(request.app.state, "openai_cost_sync", None))


@router.put("/api/openai-balance")
async def save_openai_balance(payload: BalanceCheckpoint, identity: Identity):
    require_owner(identity)
    if payload.date > datetime.now(UTC).date() or payload.critical >= payload.warning:
        raise HTTPException(422, "Проверьте дату и пороги предупреждения")
    async with async_session_maker() as session:
        value = json.dumps(payload.model_dump(mode="json"))
        row = await session.get(AppSetting, openai_balance.KEY)
        if row is None:
            session.add(AppSetting(key=openai_balance.KEY, value=value))
        else:
            row.value = value
        await session.commit()
    return {"ok": True}


@router.post("/api/openai-costs/sync")
async def sync_openai_costs(request: Request, identity: Identity, days: Days = 35):
    """Owner-only manual reconciliation with the OpenAI organization cost ledger."""
    require_owner(identity)
    synchronizer = getattr(request.app.state, "openai_cost_sync", None)
    if synchronizer is None:
        raise HTTPException(503, "Синхронизатор расходов не запущен")
    if not synchronizer.configured:
        raise HTTPException(409, "OPENAI_ADMIN_API_KEY не настроен")
    try:
        imported = await synchronizer.sync_once(days=days)
    except Exception as exc:
        raise HTTPException(502, f"OpenAI cost sync failed: {type(exc).__name__}") from exc
    return {"ok": True, "imported": imported, "synced_at": synchronizer.last_synced_at}


@router.get("/api/product-metrics")
async def product_metrics(identity: Identity, days: Days = 30):
    """Authenticated per-product sales metrics, no cross-currency summation."""
    async with async_session_maker() as session:
        return await service.product_metrics(session, days)


@router.get("/api/product-scope")
async def product_scope(identity: Identity):
    """Declare actual data coverage without pretending legacy tables are three bot ledgers."""
    return {
        "mode": "three_product_operations",
        "products": [
            {
                "id": "food_porn", "name": "Food_Porn",
                "order_source": "wallpaper_orders", "order_filter": "gift",
                "orders_in_common_feed": True,
                "note": "Карта желаний и связанные заказы из действующей таблицы.",
            },
            {
                "id": "menu_for_loved_one", "name": "Меню для любимого",
                "order_source": "menus", "order_filter": "menu",
                "orders_in_common_feed": True,
                "note": "Заказы меню из действующей таблицы.",
            },
            {
                "id": "little_legend", "name": "Little Legend",
                "order_source": "little_legend_paid_production",
                "order_filter": None, "orders_in_common_feed": False,
                "note": "Производство книг в отдельном разделе; общая финансовая сводка не включает книги.",
            },
        ],
        "consolidated_finance": False,
        "note": "Общая лента заказов и финансы пока не являются сводкой всех трёх ботов.",
    }


@router.get("/api/orders")
async def orders(
    identity: Identity,
    days: Days = 30,
    page: Page = 1,
    search: Search = "",
    product: Literal["all", "menu", "gift"] = "all",
    payment: Literal["all", "cash", "stars", "vip", "unpaid", "unclassified"] = "all",
):
    async with async_session_maker() as session:
        return await service.orders_page(session, days, product, payment, search, page)


@router.get("/api/order-recovery")
async def order_recovery(response: Response, identity: Identity, queue: Literal["payments", "menu"], page: Page = 1):
    require_owner(identity)
    response.headers["Cache-Control"] = "private, no-store"
    async with async_session_maker() as session:
        return await omni_attention.order_recovery(session, queue=queue, page=page, now=datetime.now(UTC))


class MenuArchiveRequest(Payload):
    confirmation: Literal["АРХИВИРОВАТЬ"]


@router.post("/api/orders/menu/{menu_id}/archive")
async def archive_completed_menu(menu_id: int, payload: MenuArchiveRequest, identity: Identity):
    """Owner-confirmed upload of one completed PDF, never a local/remote delete."""
    require_owner(identity)
    if not menu_archive.configured():
        raise HTTPException(503, "Архив заказов ещё не подключён.")
    root = get_settings().storage_root
    async with async_session_maker() as session:
        repo = MenuRepository(session)
        menu = await repo.get(menu_id, full=True)
        if menu is None:
            raise HTTPException(404, "Сет не найден.")
        try:
            canonical = menu_archive.menu_pdf_path(menu, root)
        except menu_archive.ArchiveUnavailable as exc:
            raise HTTPException(409, str(exc)) from None
    try:
        receipt = await asyncio.to_thread(menu_archive.archive_copy, root, canonical)
    except menu_archive.ArchiveUnavailable as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception as exc:
        logger.warning("Order archive write or read-back unavailable: %s", type(exc).__name__)
        raise HTTPException(502, "Архив не подтвердил копию. Локальный файл сохранён.") from None
    try:
        async with async_session_maker() as session:
            # Register only if this exact path is still the completed order's PDF.
            menu = await MenuRepository(session).get(menu_id, full=True, for_update=True)
            if menu is None or menu_archive.menu_pdf_path(menu, root) != canonical:
                raise menu_archive.ArchiveUnavailable("Привязка файла изменилась.")
            await storage_artifacts.register(
                session, bot_id="food_porn", connection=menu_archive.CONNECTION,
                bucket=menu_archive.BUCKET, object_key=receipt.key, order_type="menu",
                order_id=str(menu_id), kind="print_pdf", bytes_count=receipt.size, etag=receipt.etag,
            )
            service.audit(session, identity["actor"], "storage.menu.archive_verified", {
                "menu_id": menu_id, "bytes": receipt.size,
            })
            await session.commit()
    except (menu_archive.ArchiveUnavailable, IntegrityError, PermissionError):
        raise HTTPException(409, "Регистрация копии не подтверждена. Локальный файл сохранён.") from None
    return {"status": "verified", "bytes": receipt.size, "local_preserved": True}


@router.get("/api/orders/menu/{menu_id}/archive/pdf")
async def read_archived_menu(menu_id: int, identity: Identity):
    """Check the R2 copy even if the original still exists."""
    require_owner(identity)
    async with async_session_maker() as session:
        menu = await MenuRepository(session).get(menu_id, full=True)
        record = await menu_archive_read.find_pdf(session, menu, get_settings().storage_root) if menu else None
    if not record:
        raise HTTPException(404, "Проверенная копия этого PDF не найдена.")
    try:
        data = await menu_archive_read.read_pdf(record)
    except menu_archive.ArchiveUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    return Response(data, media_type="application/pdf", headers={
        "Cache-Control": "private, no-store",
        "Content-Disposition": f'attachment; filename="{record.name}"',
    })


class MenuOrderAction(Payload):
    action: Literal["retry", "resend"]
    confirmation: Literal["ПОВТОРИТЬ", "ОТПРАВИТЬ"]


@router.get("/api/orders/menu/{menu_id}")
async def menu_order_details(menu_id: int, identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        menu = await MenuRepository(session).get(menu_id, full=True)
        if menu is None:
            raise HTTPException(404, "Сет не найден.")
        details, _ = await menu_operations.inspect_order(session, menu, get_settings())
        details["archive_configured"] = menu_archive.configured()
        details["archive_pdf"] = bool(await menu_archive_read.find_pdf(session, menu, get_settings().storage_root))
        try:
            details["can_archive"] = bool(menu_archive.menu_pdf_path(menu, get_settings().storage_root))
        except menu_archive.ArchiveUnavailable:
            details["can_archive"] = False
        return details


@router.post("/api/orders/menu/{menu_id}/action")
async def menu_order_action(menu_id: int, payload: MenuOrderAction, request: Request, identity: Identity):
    require_owner(identity)
    retrying = payload.action == "retry"
    if payload.confirmation != ("ПОВТОРИТЬ" if retrying else "ОТПРАВИТЬ"):
        raise HTTPException(422, "Подтвердите выбранное действие.")
    async with async_session_maker() as session:
        menu = await MenuRepository(session).get(menu_id, full=True, for_update=True)
        if menu is None:
            raise HTTPException(404, "Сет не найден.")
        details, documents = await menu_operations.inspect_order(session, menu, get_settings())
        if not details["actions"][payload.action]:
            raise HTTPException(409, "Действие недоступно. Обновите карточку заказа.")
        runtime = getattr(request.app.state, "pipeline" if retrying else "bot", None)
        if runtime is None:
            raise HTTPException(503, "Рабочий бот недоступен. Попробуйте позже.")
        recipient = menu.customer.telegram_user_id
        recorded = menu_operations.RETRY if retrying else menu_operations.RESEND_REQUEST
        if retrying:
            menu.status = MenuStatus.QUEUED
            menu.dispatch_pending = True
        service.audit(session, identity["actor"], recorded, {"menu_id": menu_id})
        # Commit the owner action before touching the worker queue or Telegram.
        # The order row lock serializes concurrent checks for a recent action.
        await session.commit()

    if retrying:
        try:
            queued = await runtime.retry(menu_id, recipient, pending_only=True)
        except Exception:
            logger.exception("CRM retry could not confirm acceptance of menu %s", menu_id)
            queued = False
        if not queued:
            raise HTTPException(503, "Постановка в очередь не подтверждена. Проверьте состояние заказа.")
        return {"result": "queued"}

    if documents is None:
        raise HTTPException(409, "Готовые документы недоступны.")
    try:
        media = [InputMediaDocument(media=await telegram_document(doc)) for doc in documents]
    except menu_archive.ArchiveUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    # A single Telegram request for the two already-saved PDFs. Do not try
    # another send on a network timeout: Telegram might already have accepted it.
    try:
        await asyncio.wait_for(runtime.send_media_group(
            chat_id=recipient,
            media=media,
        ), timeout=45)
    except Exception as exc:
        logger.exception("CRM could not confirm resend of menu %s", menu_id)
        raise HTTPException(502, "Отправка не подтверждена. Сначала проверьте Telegram клиента.") from exc
    try:
        async with async_session_maker() as session:
            service.audit(session, identity["actor"], menu_operations.RESEND_CONFIRMED, {"menu_id": menu_id})
            await session.commit()
    except Exception:
        logger.exception("CRM sent menu %s, but did not record its delivery", menu_id)
        return {"result": "sent_audit_pending"}
    return {"result": "sent"}


@router.get("/api/customers")
async def customers(identity: Identity, search: Search = "", page: Page = 1):
    async with async_session_maker() as session:
        return await service.customers_page(session, search, page)


@router.put("/api/customers/{telegram_id}/note")
async def customer_note(telegram_id: int, payload: NoteUpdate, identity: Identity):
    async with async_session_maker() as session:
        customer = await session.scalar(
            select(Customer.id).where(Customer.telegram_user_id == telegram_id)
        )
        gift = await session.scalar(
            select(WallpaperOrder.id).where(WallpaperOrder.telegram_user_id == telegram_id).limit(1)
        )
        if not customer and not gift:
            raise HTTPException(404, "Клиент не найден")
        row = await session.get(CustomerNote, str(telegram_id))
        if row:
            row.note, row.updated_by = payload.note, identity["actor"]
        else:
            session.add(
                CustomerNote(
                    telegram_user_id=str(telegram_id),
                    note=payload.note,
                    updated_by=identity["actor"],
                )
            )
        service.audit(session, identity["actor"], "customer.note", {"telegram_id": telegram_id})
        await session.commit()
    return {"ok": True}


class CatalogRowUpdate(Payload):
    visibility: Literal["public", "test", "off"] | None = None
    prices: dict[Literal["stars", "uah", "usd"], str] = Field(default_factory=dict, max_length=3)


class ProductCatalogUpdate(Payload):
    rows: dict[Literal["menu", "gift", "video", "little_legend"], CatalogRowUpdate] = Field(max_length=4)


@router.get("/api/product-catalog")
async def read_product_catalog(response: Response, identity: Identity):
    require_owner(identity)
    response.headers["Cache-Control"] = "private, no-store"
    async with async_session_maker() as session:
        return {"rows": await catalog_rows(session)}


@router.patch("/api/product-catalog")
async def update_product_catalog(payload: ProductCatalogUpdate, identity: Identity):
    require_owner(identity)
    try:
        async with async_session_maker() as session:
            await service.save_product_catalog(
                session, {key: row.model_dump() for key, row in payload.rows.items()}, identity["actor"],
            )
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc) or "Проверьте цены") from exc
    return {"ok": True}


@router.get("/api/settings")
async def settings(identity: Identity):
    async with async_session_maker() as session:
        result = await service.crm_settings(session)
    async with async_session_maker() as session:
        result["availability"] = await product_modes(session)
        if identity.get("owner"):
            result["seasonal_looks"] = [{**theme.model_dump(mode="json"), "available_now": theme.available_on()} for theme in (await seasonal_catalog(session)).values()]
    if identity.get("owner") and type(identity.get("id")) is int:
        result["trusted_devices"] = (await qr_devices(identity))["devices"]
    config = get_settings()
    result["services"] = {
        "portmone": PaymentService(config).portmone_ready,
        "mono": PaymentService(config).mono_ready,
        "smtp": bool(config.smtp_host and config.smtp_user),
        "openai": config.openai_api_key.get_secret_value() not in {"", "replace_me"},
        "openai_costs": config.openai_admin_api_key.get_secret_value() not in {"", "replace_me"},
        "encryption": bool(config.crm_encryption_key.get_secret_value()),
    }
    return result


@router.put("/api/seasonal-looks")
async def update_seasonal_look(payload: SeasonalLook, identity: Identity):
    require_owner(identity)
    try:
        async with async_session_maker() as session:
            before = (await seasonal_catalog(session)).get(payload.code)
            # A cached pre-calendar admin form must not erase a saved schedule.
            schedule_fields = {"starts_on", "ends_on", "repeat_yearly"}
            if before is not None and schedule_fields.isdisjoint(payload.model_fields_set):
                payload = payload.model_copy(update={key: getattr(before, key) for key in schedule_fields})
            await store_seasonal(session, payload)
            service.audit(session, identity["actor"], "portrait.seasonal", {
                "before": before.model_dump(mode="json") if before else None,
                "after": payload.model_dump(mode="json"),
            })
            await session.commit()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True}


@router.patch("/api/settings")
async def save_settings(payload: SettingsUpdate, identity: Identity):
    if set(payload.values) & {"portrait_revision_standard", "portrait_revision_vip"}:
        require_owner(identity)
    try:
        async with async_session_maker() as session:
            await service.save_settings(session, payload.values, identity["actor"])
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True}


@router.patch("/api/product-availability")
async def save_product_availability(payload: SettingsUpdate, identity: Identity):
    require_owner(identity)
    if set(payload.values) - set(PRODUCT_KEYS) or any(
        value not in PRODUCT_MODES for value in payload.values.values()
    ):
        raise HTTPException(422, "Invalid product availability")
    async with async_session_maker() as session:
        for key, value in payload.values.items():
            await session.merge(AppSetting(key=f"product_availability_{key}", value=value))
        service.audit(session, identity["actor"], "products.availability", payload.values)
        await session.commit()
    return {"ok": True}


@router.put("/api/vip")
async def save_vip(payload: VIPUpdate, identity: Identity):
    require_owner(identity)
    if any(not re.fullmatch(r"@?[A-Za-z0-9_]{5,32}", name) for name in payload.names):
        raise HTTPException(422, "Telegram username: от 5 до 32 латинских букв, цифр и _")
    names = list(dict.fromkeys(name.lstrip("@").casefold() for name in payload.names))
    async with async_session_maker() as session:
        row = await session.get(AppSetting, "vip_usernames")
        if row:
            row.value = ",".join(names)
        else:
            session.add(AppSetting(key="vip_usernames", value=",".join(names)))
        service.audit(session, identity["actor"], "access.vip", {"names": names})
        await session.commit()
    return {"vip": names}


def expense_dict(row):
    return {
        "id": row.id,
        "amount": service.money(row.amount),
        "currency": row.currency,
        "category": row.category,
        "description": row.description,
        "date": str(row.occurred_on),
        "voided": row.voided,
        "void_reason": row.void_reason,
        "created_by": row.created_by,
    }


class ExpenseCategory(Payload):
    key: str = Field(min_length=1, max_length=30, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=100)
    active: bool = True
    parent: str | None = Field(default=None, max_length=30)


@router.get("/api/expense-categories")
async def expense_categories(identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        return await expense_policy.categories(session)


@router.put("/api/expense-categories")
async def save_expense_category(payload: ExpenseCategory, identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        rows = await expense_policy.categories(session)
        if payload.parent and (payload.parent == payload.key or not any(
            row["key"] == payload.parent and not row.get("parent") for row in rows
        )):
            raise HTTPException(422, "Недопустимая родительская категория")
        if payload.parent and any(row.get("parent") == payload.key for row in rows):
            raise HTTPException(422, "Категория уже содержит подкатегории")
        rows = [row for row in rows if row["key"] != payload.key]
        rows.append(payload.model_dump())
        await expense_policy.put_json(session, expense_policy.CATEGORY_KEY, rows)
        service.audit(session, identity["actor"], "expense.category", payload.model_dump())
        await session.commit()
    return {"ok": True}


@router.get("/api/expenses")
async def expenses(identity: Identity, days: Days = 30, page: Page = 1):
    begin, end = service.date_range(days)
    async with async_session_maker() as session:
        condition = [Expense.occurred_on >= begin.date(), Expense.occurred_on <= end.date()]
        total = await session.scalar(select(func.count(Expense.id)).where(*condition))
        rows = (
            (
                await session.execute(
                    select(Expense)
                    .where(*condition)
                    .order_by(Expense.occurred_on.desc(), Expense.created_at.desc())
                    .offset((page - 1) * 30)
                    .limit(30)
                )
            )
            .scalars()
            .all()
        )
        return {
            "items": [{**expense_dict(row), **await expense_policy.metadata(session, row.id)} for row in rows],
            "total": total or 0,
            "page": page,
            "limit": 30,
        }


@router.post("/api/expenses")
async def add_expense(payload: ExpenseCreate, identity: Identity):
    if payload.occurred_on > datetime.now(UTC).date():
        raise HTTPException(422, "Расход не может иметь будущую дату")
    values = payload.model_dump(exclude={"request_id", "product", "allocation", "weights"})
    meta = payload.model_dump(mode="json", include={"product", "allocation", "weights"})
    if set(payload.weights) - set(expense_policy.PRODUCTS) or any(not v.is_finite() or v < 0 for v in payload.weights.values()):
        raise HTTPException(422, "Недопустимые доли распределения")
    if payload.product == "all" and payload.allocation == "manual" and not sum(payload.weights.values()):
        raise HTTPException(422, "Укажите доли распределения")
    async with async_session_maker() as session:
        existing = await session.scalar(
            select(Expense).where(Expense.request_id == str(payload.request_id))
        )
        if not existing:
            if await finance_periods.closed_period(session, payload.occurred_on.year, payload.occurred_on.month):
                raise HTTPException(409, "Отчётный месяц закрыт")
            if not any(item["key"] == payload.category and item["active"] for item in await expense_policy.categories(session)):
                raise HTTPException(422, "Категория недоступна")
            row = Expense(
                **values, request_id=str(payload.request_id), created_by=identity["actor"]
            )
            session.add(row)
            await session.flush()
            await expense_policy.put_json(session, f"finance:expense:{row.id}", meta)
            service.audit(
                session,
                identity["actor"],
                "expense.create",
                {
                    "request_id": str(payload.request_id),
                    "amount": str(payload.amount),
                    "currency": payload.currency,
                    "category": payload.category,
                },
            )
            try:
                await session.commit()
                await session.refresh(row)
                return expense_dict(row)
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(
                    select(Expense).where(Expense.request_id == str(payload.request_id))
                )
                if existing is None:
                    raise
        if existing.created_by != identity["actor"] or any(
            getattr(existing, key) != value for key, value in values.items()
        ):
            raise HTTPException(409, "Этот request_id уже использован для другого расхода")
        return expense_dict(existing)


@router.post("/api/expenses/{expense_id}/void")
async def void_expense(expense_id: UUID, payload: VoidExpense, identity: Identity):
    async with async_session_maker() as session:
        row = await session.get(Expense, str(expense_id), with_for_update=True)
        if row is None:
            raise HTTPException(404)
        if not row.voided:
            if await finance_periods.closed_period(session, row.occurred_on.year, row.occurred_on.month):
                raise HTTPException(409, "Отчётный месяц закрыт")
            row.voided, row.void_reason = True, payload.reason
            service.audit(
                session, identity["actor"], "expense.void", {"id": row.id, "reason": payload.reason}
            )
            await session.commit()
    return {"ok": True}


@router.get("/api/ledger")
async def ledger(identity: Identity, page: Page = 1):
    from src.billing.models import Account, Transaction

    async with async_session_maker() as session:
        connection = await session.connection()
        available = await connection.run_sync(
            lambda conn: all(inspect(conn).has_table(name) for name in ("accounts", "transactions"))
        )
        if not available:
            return {"available": False, "items": [], "total": 0, "page": page, "limit": 30}
        balance = (
            await session.execute(
                select(func.sum(Account.available_balance), func.sum(Account.held_balance))
            )
        ).one()
        total = await session.scalar(select(func.count(Transaction.id)))
        rows = (
            await session.execute(
                select(Transaction, Account.owner_id)
                .join(Account)
                .order_by(Transaction.created_at.desc(), Transaction.id.desc())
                .offset((page - 1) * 30)
                .limit(30)
            )
        ).all()
        return {
            "available": True,
            "balance_minor": int(balance[0] or 0),
            "held_minor": int(balance[1] or 0),
            "total": total or 0,
            "page": page,
            "limit": 30,
            "items": [
                {
                    "id": row.id,
                    "owner": owner,
                    "amount_minor": row.amount,
                    "type": row.type.value,
                    "reference": row.reference_id,
                    "description": row.description,
                    "date": row.created_at.isoformat(),
                }
                for row, owner in rows
            ],
        }


def integration_public(row):
    return {
        "provider": row.provider,
        "enabled": row.enabled,
        "config": row.config,
        "credentials_saved": bool(row.encrypted_secrets),
        "status": row.status,
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "last_error": row.last_error,
        "report": row.report,
    }


class AdDraftDetails(Payload):
    title: str = Field(min_length=1, max_length=100, pattern=r"\S")
    audience: str = Field(default="", max_length=160)
    budget_uah: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    note: str = Field(default="", max_length=800)


class AdDraftInput(AdDraftDetails):
    product: ad_drafts.Product
    channel: ad_drafts.Channel


@router.get("/api/ads/drafts")
async def advertising_drafts(request: Request, response: Response, identity: Identity):
    require_owner(identity)
    response.headers["Cache-Control"] = "private, no-store"
    username = await ad_drafts.live_bot_name(request.app.state)
    async with async_session_maker() as session:
        return {"items": await ad_drafts.list_drafts(session, username), "bot_ready": bool(username)}


@router.post("/api/ads/drafts", status_code=201)
async def create_advertising_draft(payload: AdDraftInput, request: Request, identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        row = AdDraft(
            code=secrets.token_urlsafe(12), title=payload.title.strip(), product=payload.product,
            channel=payload.channel, audience=payload.audience.strip(),
            budget_uah=payload.budget_uah, note=payload.note.strip(),
        )
        session.add(row)
        service.audit(session, identity["actor"], "ads.draft_created", {"code": row.code, "channel": row.channel})
        await session.commit()
        await session.refresh(row)
        return ad_drafts.public_draft(row, await ad_drafts.live_bot_name(request.app.state))


@router.patch("/api/ads/drafts/{code}")
async def update_advertising_draft(code: str, payload: AdDraftDetails, identity: Identity):
    require_owner(identity)
    if not ad_drafts.CODE.fullmatch(code):
        raise HTTPException(404, "Черновик не найден")
    async with async_session_maker() as session:
        row = await session.get(AdDraft, code, with_for_update=True)
        if row is None:
            raise HTTPException(404, "Черновик не найден")
        if row.archived:
            raise HTTPException(409, "Черновик в архиве")
        row.title, row.audience = payload.title.strip(), payload.audience.strip()
        row.budget_uah, row.note = payload.budget_uah, payload.note.strip()
        service.audit(session, identity["actor"], "ads.draft_updated", {"code": code})
        await session.commit()
    return {"saved": True}


class InstagramAdBinding(Payload):
    ad_id: str = Field(pattern=r"^[0-9]{4,30}$")


@router.put("/api/ads/drafts/{code}/instagram")
async def bind_instagram_ad(code: str, payload: InstagramAdBinding, identity: Identity):
    require_owner(identity)
    if not ad_drafts.CODE.fullmatch(code):
        raise HTTPException(404, "Ссылка не найдена")
    async with async_session_maker() as session:
        row = await session.get(AdDraft, code, with_for_update=True)
        if row is None or row.channel != "instagram" or row.product not in ("menu", "kids_menu"):
            raise HTTPException(404, "Нужна ссылка Instagram для меню")
        if row.meta_ad_id == payload.ad_id:
            return {"saved": True}
        if row.archived or row.meta_ad_id is not None:
            raise HTTPException(409, "Связь уже зафиксирована. Для другого объявления создайте новую ссылку.")
        row.meta_ad_id = payload.ad_id
        service.audit(session, identity["actor"], "ads.instagram_linked", {"code": code, "ad_id": payload.ad_id})
        try:
            await session.commit()
        except IntegrityError as exc:
            raise HTTPException(409, "У объявления уже есть отдельная ссылка") from exc
    return {"saved": True}


@router.post("/api/ads/drafts/{code}/archive")
async def archive_advertising_draft(code: str, identity: Identity):
    require_owner(identity)
    if not ad_drafts.CODE.fullmatch(code):
        raise HTTPException(404, "Черновик не найден")
    async with async_session_maker() as session:
        row = await session.get(AdDraft, code, with_for_update=True)
        if row is None:
            raise HTTPException(404, "Черновик не найден")
        if not row.archived:
            row.archived = True
            service.audit(session, identity["actor"], "ads.draft_archived", {"code": code})
            await session.commit()
    return {"archived": True}


@router.get("/api/integrations")
async def advertising(identity: Identity):
    require_owner(identity)
    async with async_session_maker() as session:
        rows = (await session.execute(select(Integration))).scalars().all()
        return {"items": [integration_public(row) for row in rows]}


@router.put("/api/integrations/{provider}")
async def save_advertising(
    provider: Literal["meta", "google_ads"], payload: IntegrationUpdate, identity: Identity
):
    require_owner(identity)
    try:
        config, credentials = integrations.validate_configuration(
            provider, payload.config, payload.credentials
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    async with async_session_maker() as session:
        row = await session.get(Integration, provider, with_for_update=True)
        if row is None:
            row = Integration(provider=provider, encrypted_secrets="")
            session.add(row)
        previous = {} if payload.clear_credentials else decrypt_credentials(row.encrypted_secrets)
        previous.update(credentials)
        row.config, row.enabled = config, payload.enabled
        row.encrypted_secrets = encrypt_credentials(previous) if previous else ""
        row.status, row.last_error, row.report, row.last_checked_at = (
            "not_checked",
            None,
            None,
            None,
        )
        service.audit(
            session,
            identity["actor"],
            "integration.update",
            {
                "provider": provider,
                "enabled": row.enabled,
                "config": config,
                "secret_fields_changed": sorted(credentials),
                "credentials_cleared": payload.clear_credentials,
            },
        )
        await session.commit()
        await session.refresh(row)
        return integration_public(row)


@router.post("/api/integrations/{provider}/sync")
async def sync_advertising(
    provider: Literal["meta", "google_ads"], identity: Identity, days: Days = 30
):
    require_owner(identity)
    async with async_session_maker() as session:
        row = await session.get(Integration, provider)
        if row is None or not row.enabled:
            raise HTTPException(409, "Сначала сохраните и включите интеграцию")
        config, ciphertext = dict(row.config), row.encrypted_secrets
        credentials = decrypt_credentials(ciphertext)
    error = None
    try:
        report = await integrations.fetch_report(provider, config, credentials, days)
    except (integrations.ProviderError, ValueError, KeyError, TypeError) as exc:
        # Never persist provider response bodies, OAuth tokens or secrets.
        error = (
            str(exc)
            if isinstance(exc, integrations.ProviderError)
            else "Не удалось прочитать рекламный отчёт"
        )
        report = None
    async with async_session_maker() as session:
        row = await session.get(Integration, provider, with_for_update=True)
        if row.config != config or row.encrypted_secrets != ciphertext:
            raise HTTPException(
                409, "Настройки изменились во время синхронизации. Повторите запрос."
            )
        row.last_checked_at, row.last_error = datetime.now(UTC), error
        row.status = "error" if error else "connected"
        if report is not None:
            row.report = report
        service.audit(
            session,
            identity["actor"],
            "integration.sync",
            {"provider": provider, "days": days, "ok": error is None},
        )
        await session.commit()
        await session.refresh(row)
        return integration_public(row)


@router.get("/api/audit")
async def audit_log(identity: Identity, page: Page = 1):
    async with async_session_maker() as session:
        total = await session.scalar(select(func.count(Audit.id)))
        rows = (
            (
                await session.execute(
                    select(Audit)
                    .order_by(Audit.created_at.desc())
                    .offset((page - 1) * 30)
                    .limit(30)
                )
            )
            .scalars()
            .all()
        )
        return {
            "items": [
                {
                    "actor": row.actor,
                    "action": row.action,
                    "details": row.details,
                    "date": row.created_at.isoformat(),
                }
                for row in rows
            ],
            "total": total or 0,
            "page": page,
            "limit": 30,
        }


@router.get("/api/export/{kind}")
async def export(
    kind: Literal["customers", "orders"],
    identity: Identity,
    days: Days = 30,
    search: Search = "",
    product: Literal["all", "menu", "gift"] = "all",
    payment: Literal["all", "cash", "stars", "vip", "unpaid", "unclassified"] = "all",
):
    async with async_session_maker() as session:
        if kind == "customers":
            result = await service.customers_page(session, search=search, limit=10000)
            columns = [
                "telegram_id",
                "name",
                "phone",
                "country",
                "city",
                "language",
                "orders",
                "paid_orders",
                "note",
            ]
        else:
            result = await service.orders_page(session, days, product, payment, search, limit=10000)
            columns = [
                "product",
                "id",
                "telegram_id",
                "name",
                "status",
                "payment_kind",
                "amount",
                "stars",
                "provider",
                "created_at",
            ]
        if result["total"] > 10000:
            raise HTTPException(422, "Сузьте фильтр: экспорт содержит более 10 000 записей")
        service.audit(session, identity["actor"], "export", {"kind": kind, "rows": result["total"]})
        await session.commit()
    return Response(
        service.export_csv(result["items"], columns),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="foodporn_{kind}.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/little-legend/delivery-queue")
async def little_legend_delivery_queue(
    identity: Identity, limit: int = Query(ge=1, le=100, default=50),
):
    """Owner-only, metadata-only queue of unresolved PDF effects."""
    from app.little_legend.production_effect_ledger import (
        EffectKind,
        EffectStatus,
        production_effects,
    )

    require_owner(identity)
    async with async_session_maker() as session:
        rows = (await session.execute(select(production_effects).where(
            production_effects.c.kind == EffectKind.TELEGRAM_PDF.value,
            production_effects.c.status != EffectStatus.CONFIRMED.value,
        ).order_by(
            production_effects.c.updated_at.desc(),
            production_effects.c.effect_key,
        ).limit(limit))).mappings().all()
    return {
        "items": [
            {
                "story_id": row["story_id"],
                "owner_id": row["owner_id"],
                "effect_status": row["status"],
                "updated_at": row["updated_at"].isoformat(),
                "requires_manual_review": row["status"] in {
                    EffectStatus.DISPATCHED.value, EffectStatus.UNCERTAIN.value,
                },
            }
            for row in rows
        ],
        "automatic_retry_enabled": False,
    }


@router.get("/api/little-legend/paid-production")
async def little_legend_paid_production(
    identity: Identity, limit: int = Query(ge=1, le=100, default=50),
):
    """Owner-only paid-book production dashboard with actionable diagnostics.

    Never exposes child manuscripts, Telegram tokens, asset keys or PDF bytes.
    """
    from app.little_legend.fulfillment_ops import report

    require_owner(identity)
    return await report(limit=limit)


@router.get("/api/little-legend/delivery-queue/{owner_id}/{story_id}")
async def little_legend_delivery_detail(
    owner_id: int, story_id: int, identity: Identity,
):
    """Owner-only diagnosis without children's text or PDF bytes."""
    from app.little_legend.delivery_reconciliation import diagnose_delivery

    require_owner(identity)
    try:
        diagnosis = await diagnose_delivery(owner_id=owner_id, story_id=story_id)
    except PermissionError as exc:
        raise HTTPException(404, "Release not found") from exc
    return {
        "story_id": diagnosis.story_id,
        "owner_id": diagnosis.owner_id,
        "action": diagnosis.action.value,
        "effect_status": diagnosis.effect_status.value if diagnosis.effect_status else None,
        "manifest_status": diagnosis.manifest_status.value if diagnosis.manifest_status else None,
        "telegram_message_id": diagnosis.telegram_message_id,
    }


@router.post("/api/little-legend/delivery-queue/{owner_id}/{story_id}/repair")
async def little_legend_delivery_repair(
    owner_id: int, story_id: int, identity: Identity,
):
    """Repair confirmed ledger projection only; audit all operator attempts."""
    from app.little_legend.delivery_reconciliation import repair_confirmed_projection

    require_owner(identity)
    try:
        diagnosis = await repair_confirmed_projection(owner_id=owner_id, story_id=story_id)
    except PermissionError as exc:
        raise HTTPException(404, "Release not found") from exc
    async with async_session_maker() as session:
        session.add(Audit(
            actor=identity["actor"], action="little_legend_delivery_repair",
            details={
                "owner_id": owner_id, "story_id": story_id,
                "result": diagnosis.action.value,
            },
        ))
        await session.commit()
    return {
        "story_id": story_id,
        "action": diagnosis.action.value,
        "telegram_message_id": diagnosis.telegram_message_id,
        "automatic_retry_enabled": False,
    }


@router.get("/api/little-legend/retention-operations")
async def little_legend_retention_operations(
    identity: Identity,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Owner-only aggregate retention history, no child/media identifiers."""
    require_owner(identity)
    async with async_session_maker() as session:
        runs = await recent_retention_runs(session, limit=limit)
        alert = await alert_delivery_status(session)
    latest = runs[0] if runs else None
    return {
        "latest": latest,
        "alert_delivery": alert,
        "runs": runs,
        "total_returned": len(runs),
        "read_only": True,
        "photo_upload_enabled_by_this_endpoint": False,
    }
