"""Tax estimates are manual-rate and paid history is independent, only for owners."""
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.crm import security, tax_calculator
from app.crm.models import TaxPayment
from app.database.models import Customer, Language, Menu, MenuStatus, WallpaperOrder
from test_mini_crm import crm, signed  # noqa: F401

ROOT = "/crm/api/finance/tax"
NOVEMBER = {"year": 2026, "month": 11}
PAID = datetime(2026, 11, 24, 12, tzinfo=UTC)


async def seed_income(fixture):
    async with fixture.engine.begin() as connection:
        await connection.exec_driver_sql(
            "CREATE TABLE little_legend_order_quotes (id INTEGER PRIMARY KEY, owner_id INTEGER, "
            "edition TEXT, currency TEXT, price_minor INTEGER)"
        )
        await connection.exec_driver_sql(
            "CREATE TABLE little_legend_payment_receipts (quote_id INTEGER PRIMARY KEY, owner_id INTEGER, "
            "provider TEXT, amount_minor INTEGER, currency TEXT, verified_at DATETIME)"
        )
        await connection.exec_driver_sql(
            "INSERT INTO little_legend_order_quotes VALUES (1, 7, 'digital', 'UAH', 20000), "
            "(2, 7, 'digital', 'UAH', 11000)"
        )
        await connection.exec_driver_sql(
            "INSERT INTO little_legend_payment_receipts VALUES "
            "(1, 7, 'wayforpay', 20000, 'UAH', '2026-11-25 12:00:00'), "
            "(2, 999, 'wayforpay', 11000, 'UAH', '2026-11-25 12:00:00')"
        )
    async with fixture.factory() as session:
        session.add(Customer(id=1, telegram_user_id=7, name="Demo", phone="+380000", language=Language.RU, country="Ukraine", city="Kyiv"))
        for ident, provider, amount, stamp, stars in [
            (1, "wayforpay", "500", PAID, None),
            (2, "telegram_stars", "500", PAID, 25),
            (3, "vip_bypass", "500", PAID, None),
            (4, "wayforpay", "45", None, None),
        ]:
            session.add(Menu(id=ident, customer_id=1, status=MenuStatus.COMPLETED, is_paid=True,
                             payment_system=provider, price_amount=Decimal(amount), paid_at=stamp,
                             stars_amount=stars, created_at=datetime(2026, 9, 15, tzinfo=UTC)))
        session.add(WallpaperOrder(
            id=1, telegram_user_id=7, amount=Decimal("300"), mobile_path="a.png",
            desktop_path="b.png", paid=True, paid_at=PAID, payment_system="wayforpay",
        ))
        await session.commit()


async def test_tax_calculator_receipts_rates_and_paid_history(crm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tax_calculator, "today_local", lambda: date(2026, 12, 17))
    await seed_income(crm)
    headers = signed()
    anon = await crm.client.get(ROOT + "?year=2026")
    assert anon.status_code == 401
    scoped = crm.settings.model_copy(update={"crm_vip_telegram_ids": (17,)})
    monkeypatch.setattr(security, "get_settings", lambda: scoped)
    assert (await crm.client.get(ROOT + "?year=2026", headers=signed(17))).status_code == 403
    assert (await crm.client.put(ROOT + "/rate", headers=signed(17),
                                json={**NOVEMBER, "rate_pct": "6"})).status_code == 403

    async def report():
        r = await crm.client.get(ROOT + "?year=2026", headers=headers)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "private, no-store"
        return r.json()

    initial = await report()
    nov = initial["months"][10]
    assert nov["cash_uah"] == "1000.00"
    assert nov["products_uah"] == {"menu": "500.00", "gift": "300.00", "little_legend": "200.00"}
    assert nov["stars_excluded"] == 25 and nov["estimated_uah"] is None
    assert initial["months"][8]["cash_uah"] == "0.00"
    assert initial["undated"] == {"cash_count": 1, "cash_uah": "45.00"}
    assert initial["months"][11]["can_record_payment"] is False
    assert (await crm.client.put(ROOT + "/rate", headers=headers,
                                json={**NOVEMBER, "rate_pct": "101"})).status_code == 422
    assert (await crm.client.put(ROOT + "/rate", headers=headers,
                                json={**NOVEMBER, "rate_pct": "6.25"})).status_code == 200
    nov = (await report())["months"][10]
    assert nov["estimated_uah"] == "62.50" and nov["remaining_uah"] == "62.50"
    assert (await crm.client.put(ROOT + "/rate", headers=headers,
                                json={"year": 2027, "month": 1, "rate_pct": "5"})).status_code == 422

    payment = {**NOVEMBER, "request_id": str(uuid4()), "paid_on": "2026-12-04", "amount_uah": "30.00",
               "note": "Квитанция 42"}
    for _ in range(2):
        assert (await crm.client.post(ROOT + "/payments", headers=headers, json=payment)).status_code == 200
    assert (await crm.client.post(ROOT + "/payments", headers=headers,
                                 json={**payment, "amount_uah": "31.00"})).status_code == 409
    assert (await crm.client.post(ROOT + "/payments", headers=headers, json={
        **payment, "request_id": str(uuid4()), "month": 12,
    })).status_code == 422
    assert (await crm.client.post(ROOT + "/payments", headers=headers, json={
        **payment, "request_id": str(uuid4()), "paid_on": "2026-12-18",
    })).status_code == 422
    history = await report()
    assert history["months"][10]["paid_uah"] == "30.00"
    assert history["months"][10]["remaining_uah"] == "32.50"
    assert history["total_paid_uah"] == "30.00"
    assert len(history["payments"]) == 1 and history["payments"][0]["paid_on"] == "2026-12-04"

    assert (await crm.client.put(ROOT + "/rate", headers=headers,
                                json={**NOVEMBER, "rate_pct": "0"})).status_code == 200
    zero = (await report())["months"][10]
    assert zero["estimated_uah"] == "0.00" and zero["overpaid_uah"] == "30.00"
    assert (await crm.client.put(ROOT + "/rate", headers=headers,
                                json={**NOVEMBER, "rate_pct": None})).status_code == 200
    unset = (await report())["months"][10]
    assert unset["estimated_uah"] is None and unset["paid_uah"] == "30.00"

    path = ROOT + f"/payments/{payment['request_id']}/reverse"
    reversal = {"request_id": str(uuid4()), "reason": "Внесён ошибочный платёж"}
    for _ in range(2):
        assert (await crm.client.post(path, headers=headers, json=reversal)).status_code == 200
    assert (await crm.client.post(path, headers=headers,
                                 json={**reversal, "request_id": str(uuid4())})).status_code == 409
    final = await report()
    assert final["months"][10]["paid_uah"] == "0.00"
    assert final["total_paid_uah"] == "0.00"
    assert len(final["payments"]) == 2
    assert any(row["reversal"] for row in final["payments"])
    assert any(row["reversed"] and row["note"] == "Квитанция 42" for row in final["payments"])
    async with crm.factory() as session:
        rows = (await session.scalars(select(TaxPayment))).all()
        assert len(rows) == 2 and all(row.amount_minor == 3000 for row in rows)


def test_tax_calculator_rounds_to_kopecks():
    assert tax_calculator.payable(Decimal("0.10"), 500) == Decimal("0.01")
    assert tax_calculator.payable(Decimal("0.10"), None) is None


async def test_tax_script_is_served_with_finance_theme(crm):  # noqa: F811
    html = await crm.client.get("/crm")
    js = await crm.client.get("/crm/static/crm.js")
    css = await crm.client.get("/crm/static/crm.css")
    assert html.text.count("finance-tax-v1") == 2
    assert "Налоговый калькулятор" in js.text and "Скорректировать оплату" in js.text
    assert "body.crm-finance" in css.text and "overflow-x:auto" in css.text
