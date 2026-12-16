from decimal import Decimal

from app.crm.expense_policy import allocate


def test_equal_allocation_preserves_total():
    shares = allocate("100.00", "all", "equal", {}, {})
    assert sum(shares.values()) == Decimal("100.00")
    assert len(shares) == 3


def test_revenue_allocation():
    shares = allocate("120", "all", "revenue", {"menu": 3, "gift": 1}, {})
    assert shares["menu"] == Decimal("90")
    assert shares["gift"] == Decimal("30")


def test_missing_basis_stays_unallocated():
    assert allocate("10", "all", "orders", {}, {}) == {"unallocated": Decimal("10")}


def test_direct_expense():
    assert allocate("10", "menu", "equal", {}, {}) == {"menu": Decimal("10")}
