"""Signed, exact-period access to the Mini CRM export with no private details."""
import hashlib
import hmac
import time
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from test_crm_tax_calculator import NOVEMBER, ROOT, seed_income

from app.crm import omni_finance as f
from app.crm.models import Expense
from test_mini_crm import crm, signed  # noqa: F401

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


@pytest.mark.asyncio
async def test_owner_payment_and_reversal_flow_into_signed_monthly_report(crm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(f, "async_session_maker", crm.factory)
    monkeypatch.setattr(f.tax_calculator, "today_local", lambda: date(2026, 12, 17))
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    await seed_income(crm)
    headers = signed()
    rate = {**NOVEMBER, "rate_pct": "6.25"}
    assert (await crm.client.put(ROOT + "/rate", headers=headers, json=rate)).status_code == 200
    payment_id, reversal_id = str(uuid.uuid4()), str(uuid.uuid4())
    payment = {**NOVEMBER, "request_id": payment_id, "paid_on": "2026-12-04",
               "amount_uah": "30.00", "note": "private tax payment memo"}
    assert (await crm.client.post(ROOT + "/payments", headers=headers, json=payment)).status_code == 200

    async def exported(query):
        response = await crm.client.get(f"{f.PATH}?{query}", headers=sign(query))
        assert response.status_code == 200
        assert not any(private in response.text for private in (
            payment_id, reversal_id, "private tax payment memo", "private reversal memo",
        ))
        return response

    query = "period=month&year=2026&index=11"
    response = await exported(query)
    tax = next(t for t in response.json()["tables"] if t["title"] == f.TAX_TABLE_TITLE)
    expected = ["2026-11", "1000.00", "25", "6.25", "62.50", "30.00", "32.50", "0.00"]
    assert tax["rows"] == [expected]
    assert "2026-12-04" not in str(tax)
    assert "ФОП" in tax["note"]
    quarter = await exported("period=quarter&year=2026&index=4")
    table = next(t for t in quarter.json()["tables"] if t["title"] == f.TAX_TABLE_TITLE)
    assert [row[0] for row in table["rows"]] == ["2026-10", "2026-11", "2026-12"]
    assert table["rows"][0][3:5] == ["—", "—"]
    assert table["rows"][1] == expected

    reversal = {"request_id": reversal_id, "reason": "private reversal memo"}
    path = ROOT + f"/payments/{payment_id}/reverse"
    assert (await crm.client.post(path, headers=headers, json=reversal)).status_code == 200
    report = next(t for t in (await exported(query)).json()["tables"] if t["title"] == f.TAX_TABLE_TITLE)
    assert report["rows"][0][5:] == ["0.00", "62.50", "0.00"]
