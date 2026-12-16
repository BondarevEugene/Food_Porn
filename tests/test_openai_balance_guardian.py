from decimal import Decimal

import pytest

from app.crm.openai_balance import estimate_balance


@pytest.mark.parametrize(
    ("balance", "spent", "remaining", "status"),
    [
        (None, 0, None, "unconfigured"),
        ("30", "11.58", Decimal("18.42"), "normal"),
        ("20", "10", Decimal("10"), "warning"),
        ("20", "15", Decimal("5"), "critical"),
        ("5", "7", Decimal("-2"), "critical"),
    ],
)
def test_balance_guardian_thresholds(balance, spent, remaining, status):
    assert estimate_balance(balance, spent, Decimal("10"), Decimal("5")) == (remaining, status)
