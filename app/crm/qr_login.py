"""Telegram-approved, browser-bound QR login; no reusable password or bearer QR."""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update

from app.crm.models import Audit, CRMQRChallenge, CRMTrustedSession

QR_TTL = timedelta(minutes=3)
TRUSTED_TTL = timedelta(days=30)
SHORT_TTL = timedelta(hours=8)
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")
DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def verification_code(token: str) -> str:
    return f"{int(digest(token)[:10], 16) % 1000000:06d}"


def device_label(user_agent: str) -> str:
    """No full user agent, IP or identifying browser telemetry in the ledger."""
    platform = next((name for name in ("Windows", "Android", "iPhone", "iPad", "Macintosh", "Linux")
                     if name in user_agent), "Браузер")
    browser = next((name for marker, name in (("Edg/", "Edge"), ("Firefox/", "Firefox"),
                     ("Chrome/", "Chrome"), ("Safari/", "Safari")) if marker in user_agent), "")
    return f"{platform} · {browser}".strip(" ·")[:80]


async def create_challenge(factory, *, label: str, remember: bool) -> tuple[str, str]:
    token, browser_secret = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    async with factory() as session:
        await session.execute(delete(CRMQRChallenge).where(CRMQRChallenge.expires_at < now - timedelta(minutes=10)))
        await session.execute(delete(CRMTrustedSession).where(CRMTrustedSession.expires_at < now - timedelta(days=7)))
        pending = await session.scalar(select(func.count()).select_from(CRMQRChallenge)
                                       .where(CRMQRChallenge.expires_at > now, CRMQRChallenge.used_at.is_(None)))
        if pending >= 1000:
            raise ValueError("Too many pending login requests")
        session.add(CRMQRChallenge(token_hash=digest(token), browser_hash=digest(browser_secret),
                                   created_at=now, expires_at=now+QR_TTL, remember=remember,
                                   device_label=label))
        await session.commit()
    return token, browser_secret


async def pending_challenge(factory, token: str):
    if not TOKEN_RE.fullmatch(token):
        return None
    async with factory() as session:
        return await session.scalar(select(CRMQRChallenge).where(
            CRMQRChallenge.token_hash == digest(token),
            CRMQRChallenge.expires_at > datetime.now(UTC),
            CRMQRChallenge.approved_by.is_(None), CRMQRChallenge.rejected_at.is_(None),
            CRMQRChallenge.used_at.is_(None),
        ))


async def decide_challenge(factory, token: str, owner_id: int, *, approve: bool, owner_ids) -> bool:
    if owner_id not in owner_ids or not TOKEN_RE.fullmatch(token):
        return False
    now = datetime.now(UTC)
    values = {"approved_by": owner_id, "approved_at": now} if approve else {"rejected_at": now}
    async with factory() as session:
        result = await session.execute(update(CRMQRChallenge).where(
            CRMQRChallenge.token_hash == digest(token),
            CRMQRChallenge.expires_at > now, CRMQRChallenge.used_at.is_(None),
            CRMQRChallenge.approved_by.is_(None), CRMQRChallenge.rejected_at.is_(None),
        ).values(**values))
        await session.commit()
        return result.rowcount == 1


async def poll_challenge(factory, token: str, browser_secret: str, owner_ids):
    """Only the browser which made the request can atomically claim approval."""
    if not TOKEN_RE.fullmatch(token) or not DEVICE_RE.fullmatch(browser_secret):
        return "expired", None
    now = datetime.now(UTC)
    async with factory() as session:
        query = (CRMQRChallenge.token_hash == digest(token), CRMQRChallenge.browser_hash == digest(browser_secret),
                 CRMQRChallenge.expires_at > now, CRMQRChallenge.used_at.is_(None))
        row = await session.scalar(select(CRMQRChallenge).where(*query))
        if row is None:
            return "expired", None
        if row.rejected_at is not None:
            return "rejected", None
        if row.approved_by is None:
            return "pending", None
        if row.approved_by not in owner_ids:
            return "rejected", None
        result = await session.execute(update(CRMQRChallenge).where(
            *query, CRMQRChallenge.approved_by == row.approved_by,
            CRMQRChallenge.rejected_at.is_(None),
        ).values(used_at=now).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            await session.rollback()
            return "expired", None
        device_token = secrets.token_urlsafe(32)
        session.add(CRMTrustedSession(token_hash=digest(device_token), telegram_user_id=row.approved_by,
                                      device_label=row.device_label, created_at=now,
                                      expires_at=now + (TRUSTED_TTL if row.remember else SHORT_TTL)))
        session.add(Audit(actor=f"telegram:{row.approved_by}", action="crm.qr.login",
                          details={"device": row.device_label, "trusted": row.remember}))
        await session.commit()
        return "approved", device_token


async def verify_device(factory, token: str, owner_ids):
    if not isinstance(token, str) or not DEVICE_RE.fullmatch(token):
        return None
    async with factory() as session:
        row = await session.scalar(select(CRMTrustedSession).where(
            CRMTrustedSession.token_hash == digest(token), CRMTrustedSession.expires_at > datetime.now(UTC),
            CRMTrustedSession.revoked_at.is_(None),
        ))
        if row is None or row.telegram_user_id not in owner_ids:
            return None
        return row


async def revoke_device(factory, *, owner_id: int, device_id: str | None = None, token: str | None = None) -> int:
    predicates = [CRMTrustedSession.telegram_user_id == owner_id, CRMTrustedSession.revoked_at.is_(None)]
    if device_id is not None:
        predicates.append(CRMTrustedSession.id == device_id)
    if token is not None:
        if not DEVICE_RE.fullmatch(token):
            return 0
        predicates.append(CRMTrustedSession.token_hash == digest(token))
    async with factory() as session:
        result = await session.execute(update(CRMTrustedSession).where(*predicates).values(revoked_at=datetime.now(UTC)))
        if result.rowcount:
            session.add(Audit(actor=f"telegram:{owner_id}", action="crm.qr.revoke", details={"count": result.rowcount}))
        await session.commit()
        return result.rowcount
