from decimal import Decimal

from app.crm.profitability import percent


def test_profitability_ratios():
    assert percent(70, 100) == "70.00"
    assert percent(70, 30) == "233.33"
    assert percent(-20, 100) == "-20.00"
    assert percent(Decimal("0"), 0) is None
