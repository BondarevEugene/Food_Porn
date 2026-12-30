"""Signed, bounded reading of Telegram Stars; the bot token stays in this service."""
from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from decimal import Decimal

from aiogram import Bot
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.crm.omni_finance import HEADERS, verify

PATH = "/internal/omni/v1/stars"
QUERY = "scope=balance"
router = APIRouter(include_in_schema=False)


def amount(data):
    return Decimal(data["amount"]) + Decimal(data.get("nanostar_amount") or 0) / 1_000_000_000


def project(data):
    incoming = data.get("source")
    outgoing = data.get("receiver")
    if bool(incoming) == bool(outgoing):
        raise ValueError("Unknown direction")
    partner = incoming or outgoing
    at = data["date"]
    if isinstance(at, str):
        at = int(datetime.fromisoformat(at).timestamp())
    return {
        "id": hashlib.sha256(str(data["id"]).encode()).hexdigest(),
        "date": at, "direction": "in" if incoming else "out",
        "amount": str(abs(amount(data))), "kind": partner.get("transaction_type") or partner["type"],
        "state": (partner.get("withdrawal_state") or {}).get("type", ""),
    }


async def snapshot():
    async with Bot(token=get_settings().bot_token) as bot:
        async with asyncio.timeout(10):
            balance = await bot.get_my_star_balance()
            history = await bot.get_star_transactions(offset=0, limit=100)
    rows = [project(row.model_dump(mode="json")) for row in history.transactions]
    return {"version": 1, "bot_key": "food_porn", "generated_at": datetime.now(UTC).isoformat(),
            "balance": str(amount(balance.model_dump(mode="json"))),
            "transactions": rows, "truncated": len(rows) == 100}


@router.get(PATH)
async def report(request: Request):
    verify(request, QUERY, path=PATH)
    try:
        data = await snapshot()
    except Exception:
        # No exception text, tokens, or upstream response details in the API.
        raise HTTPException(503, "Telegram Stars недоступны", headers=HEADERS) from None
    return JSONResponse(data, headers=HEADERS)
