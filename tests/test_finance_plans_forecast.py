from decimal import Decimal

from app.crm.finance_plans import planned_in_month
from app.crm.openai_balance import forecast_days


def test_quarterly_plan_across_years():
    plan = {"active": True, "start": "2026-11-01", "repeat": "quarterly", "end": "2027-03-01"}
    assert planned_in_month(plan, 2026, 11)
    assert planned_in_month(plan, 2027, 2)
    assert not planned_in_month(plan, 2027, 1)
    assert not planned_in_month(plan, 2027, 5)


def test_disabled_plan():
    assert not planned_in_month({"active": False}, 2026, 1)


def test_forecast():
    assert forecast_days(Decimal("20"), Decimal("2"), 5) == Decimal("7.5")
    assert forecast_days(Decimal("3"), Decimal("2"), 5) == 0
    assert forecast_days(None, Decimal("2")) is None
    assert forecast_days(Decimal("20"), 0) is None
