"""Signed, exact-period access to the Mini CRM export with no private details."""
import hashlib
import hmac
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.crm import omni_finance as f
from app.crm.models import Expense
from test_mini_crm import crm  # noqa: F401

KEY = "ab" * 32


def sign(query, stamp=None):
    stamp = stamp or str(int(time.time()))
    text = f"{stamp}.GET.{f.PATH}?{query}".encode()
    return {"X-Omni-Timestamp": stamp, "X-Omni-Signature": hmac.new(KEY.encode(), text, hashlib.sha256).hexdigest()}


@pytest.mark.asyncio
async def test_report_auth_is_fail_closed(crm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(f, "async_session_maker", crm.factory)
    query = "period=month&year=2026&index=12"
    path = f"{f.PATH}?{query}"
    monkeypatch.delenv("OMNI_ADMIN_FINANCE_READ_KEY", raising=False)
    assert (await crm.client.get(path, headers=sign(query))).status_code == 503
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    assert (await crm.client.get(path)).status_code == 403
    assert (await crm.client.get(path, headers=sign(query, str(int(time.time()) - 61)))).status_code == 403
    assert (await crm.client.get(f"{f.PATH}?year=2026&index=12&period=month", headers=sign(query))).status_code == 403
    assert (await crm.client.get(f"{path}&index=12", headers=sign(query))).status_code == 403
    bad = "period=half&year=2026&index=3"
    assert (await crm.client.get(f"{f.PATH}?{bad}", headers=sign(bad))).status_code == 422
    assert (await crm.client.post(path, headers=sign(query))).status_code == 405


@pytest.mark.asyncio
async def test_real_mini_crm_report_never_shares_customer_and_expense_details(crm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(f, "async_session_maker", crm.factory)
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    date = datetime.now(UTC).date()
    async with crm.engine.begin() as connection:
        await connection.exec_driver_sql(
            "CREATE TABLE little_legend_order_quotes (id INTEGER PRIMARY KEY, owner_id INTEGER, "
            "edition TEXT, currency TEXT, price_minor INTEGER)"
        )
        await connection.exec_driver_sql(
            "CREATE TABLE little_legend_payment_receipts (quote_id INTEGER PRIMARY KEY, owner_id INTEGER, "
            "provider TEXT, provider_reference TEXT, amount_minor INTEGER, currency TEXT, verified_at DATETIME)"
        )
        await connection.exec_driver_sql("INSERT INTO little_legend_order_quotes VALUES (1, 77, 'digital', 'UAH', 2110)")
        await connection.exec_driver_sql(
            "INSERT INTO little_legend_payment_receipts VALUES "
            "(1, 77, 'wayforpay', 'private-receipt-ref', 2110, 'UAH', ?)",
            (f"{date.isoformat()} 00:00:00",),
        )
    async with crm.factory() as session:
        session.add(Expense(amount=Decimal("12.34"), currency="USD", category="hosting",
                            description="private expense description", created_by="private operator",
                            occurred_on=date, request_id=str(uuid.uuid4())))
        await session.commit()
    query = f"period=month&year={date.year}&index={date.month}"
    response = await crm.client.get(f"{f.PATH}?{query}", headers=sign(query))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert not any(x in response.text for x in ("private expense description", "private operator", "private-receipt-ref"))
    data = response.json()
    assert data["version"] == 1 and data["bot_key"] == "food_porn"
    assert data["period"] == {"kind": "month", "year": date.year, "index": date.month}
    tables = {t["title"]: t for t in data["tables"]}
    assert not any(t.get("note", "").startswith("Не удалось получить") for t in tables.values()), tables.keys()
    assert ["Ручные расходы", "12.34", "USD"] in tables["Календарная сводка"]["rows"]
    assert ["Общие", "Хостинг", "USD", "Учтён", "1", "12.34"] in tables["Журнал расходов за выбранный период"]["rows"]
    assert ["Выручка", "21.10", "UAH"] in tables["Финансовый результат за выбранный год"]["rows"]
    assert any(row[1] == "Little Legend" and row[4] == "21.10" for row in tables["Рентабельность продуктов"]["rows"])
    assert "Бюджет: план и факт" in tables and "Баланс OpenAI" in tables


def test_all_rows_or_explicit_overflow():
    assert len(f.table("Test", ["A"], ([str(i)] for i in range(120)))["rows"]) == 120
    over = f.table("Test", ["A"], ([str(i)] for i in range(121)))
    assert over["rows"] == [] and "121" in over["note"]
