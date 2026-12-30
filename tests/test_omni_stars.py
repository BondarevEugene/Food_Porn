"""Allowlisted Bot API reads, no customer data or payment mutations."""
import hashlib
import hmac
import time

from app.crm import omni_stars as s
from test_mini_crm import crm  # noqa: F401

KEY = "ab" * 32


def sign(query=s.QUERY, timestamp=None):
    stamp = timestamp or str(int(time.time()))
    message = f"{stamp}.GET.{s.PATH}?{query}".encode()
    return {"X-Omni-Timestamp": stamp,
            "X-Omni-Signature": hmac.new(KEY.encode(), message, hashlib.sha256).hexdigest()}


def test_project():
    data = {"id": "internal-private-id", "date": 1798660000, "amount": 12,
            "nanostar_amount": 250000000,
            "source": {"type": "user", "transaction_type": "invoice_payment",
                       "user": {"first_name": "secret-person"}}}
    result = s.project(data)
    assert result["amount"] == "12.25"
    assert result["direction"] == "in"
    assert "secret-person" not in repr(result)
    assert "internal-private-id" not in repr(result)
    assert s.project({"id": "refund", "date": 1798660000, "amount": 5,
                      "receiver": {"type": "fragment", "withdrawal_state": {"type": "pending"}}})["state"] == "pending"


async def test_signed_only(crm, monkeypatch):  # noqa: F811
    calls = []

    async def fake():
        calls.append(True)
        return {"balance": "10.5", "transactions": []}

    monkeypatch.setattr(s, "snapshot", fake)
    url = s.PATH + "?" + s.QUERY
    monkeypatch.delenv("OMNI_ADMIN_FINANCE_READ_KEY", raising=False)
    assert (await crm.client.get(url, headers=sign())).status_code == 503
    monkeypatch.setenv("OMNI_ADMIN_FINANCE_READ_KEY", KEY)
    assert (await crm.client.get(url)).status_code == 403
    assert (await crm.client.get(url + "&x=1", headers=sign())).status_code == 403
    assert (await crm.client.get(url, headers=sign(timestamp=str(int(time.time())-120)))).status_code == 403
    assert not calls
    response = await crm.client.get(url, headers=sign())
    assert response.status_code == 200
    assert response.json()["balance"] == "10.5"
    assert response.headers["cache-control"] == "private, no-store"
    assert calls == [True]
    assert (await crm.client.post(url, headers=sign())).status_code == 405


def test_aiogram_datetime_is_projected_to_unix():
    data = {"id": "id", "date": "2026-12-30T10:00:00Z", "amount": 1,
            "source": {"type": "user", "transaction_type": "invoice_payment"}}
    assert isinstance(s.project(data)["date"], int)
