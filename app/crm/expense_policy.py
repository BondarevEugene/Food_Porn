"""Configurable management accounting metadata, preserving the existing expense ledger."""

import json
from decimal import Decimal

from app.database.models import AppSetting

CATEGORY_KEY = "finance:expense_categories"
DEFAULT_CATEGORIES = {
    "ads": "Реклама", "api": "OpenAI / API", "printing": "Печать",
    "delivery": "Доставка", "hosting": "Хостинг", "other": "Прочее",
    "tax": "Налоги", "bank": "Комиссии", "salary": "Оплата труда",
    "subscriptions": "Подписки",
}
PRODUCTS = ("menu", "gift", "little_legend")


async def categories(session):
    row = await session.get(AppSetting, CATEGORY_KEY)
    return json.loads(row.value) if row else [
        {"key": key, "name": name, "active": True, "parent": None}
        for key, name in DEFAULT_CATEGORIES.items()
    ]


async def put_json(session, key, value):
    row = await session.get(AppSetting, key)
    data = json.dumps(value, ensure_ascii=False)
    if row:
        row.value = data
    else:
        session.add(AppSetting(key=key, value=data))


async def metadata(session, expense_id):
    row = await session.get(AppSetting, f"finance:expense:{expense_id}")
    return json.loads(row.value) if row else {}


def allocate(amount, product, method, revenue, orders, weights=None):
    """Return allocated UAH amounts; retain unresolved balances explicitly."""
    amount = Decimal(str(amount))
    if product in PRODUCTS:
        return {product: amount}
    if method == "none":
        return {"unallocated": amount}
    bases = {
        "revenue": revenue, "orders": orders, "equal": dict.fromkeys(PRODUCTS, 1),
        "manual": weights or {},
    }.get(method, {})
    shares = {key: max(Decimal(0), Decimal(str(bases.get(key, 0)))) for key in PRODUCTS}
    total = sum(shares.values())
    if not total:
        return {"unallocated": amount}
    result = {key: (amount * share / total).quantize(Decimal("0.01")) for key, share in shares.items()}
    result[max(shares, key=shares.get)] += amount - sum(result.values())
    return result
