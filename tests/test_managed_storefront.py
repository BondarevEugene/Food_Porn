"""Trusted storefront controls only the order of rows the bot already allowed."""

import hmac
import json

import httpx
import pytest
from aiogram.types import InlineKeyboardButton

from app.services import managed_storefront as storefront


def row(*callbacks):
    return [InlineKeyboardButton(text=name, callback_data=name) for name in callbacks]


@pytest.mark.asyncio
async def test_storefront_fetch_and_receipt_do_not_change_visibility_or_service_buttons(monkeypatch):
    clock = 123
    secret = "a" * 64
    order = ["home_gift", "home_book", "home_examples", "home_menu"]
    reads, receipts = [], []
    invalid = False
    reset = False

    def transport(request):
        if request.method == "POST":
            assert request.url.path == storefront.PATH + "/receipt"
            mac = hmac.digest(secret.encode(), storefront.RECEIPT + request.headers["X-Timestamp"].encode()
                              + b"\n" + request.content, "sha256").hex()
            assert request.headers["X-Signature"] == mac
            receipts.append(json.loads(request.content)["version"])
            return httpx.Response(204)
        reads.append(request.url.path)
        assert request.url.path == storefront.PATH
        nonce = request.headers["X-Nonce"]
        intent = f"GET\n{storefront.PATH}\n{request.headers['X-Timestamp']}\n{nonce}\n123".encode()
        assert request.headers["X-Signature"] == hmac.digest(secret.encode(), intent, "sha256").hex()
        data = ({"version": 0, "order": storefront.DEFAULT} if reset else
                {"version": 1, "order": order if not invalid else order[:-1] + ["admin_home"]})
        body = json.dumps(data).encode()
        signature = hmac.digest(secret.encode(), storefront.DOMAIN + nonce.encode() + b"\n" + body, "sha256").hex()
        return httpx.Response(200, content=body, headers={"X-Graph-Signature": signature})

    monkeypatch.setattr(storefront, "_cached", None)
    monkeypatch.setattr(storefront.time, "monotonic", lambda: clock)
    # A rollout must not re-add the gift if already withheld by access mode.
    orders = row("home_orders", "home_prices")
    help_row = row("home_services")
    admin_row = row("admin_home")
    allowed = [row("prod_food_porn"), row("home_examples"), row("prod_little_legend"), orders, help_row, admin_row]
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        opts = {"key": "food_porn", "secret": secret, "telegram_id": 123}
        await storefront.refresh(client, origin="https://other.invalid", **opts)
        assert not reads
        await storefront.refresh(client, origin=storefront.ORIGIN, **opts)
        actual = storefront.apply_order(allowed)
        assert [r[0].callback_data for r in actual[:3]] == ["prod_little_legend", "home_examples", "prod_food_porn"]
        assert actual[3:] == [orders, help_row, admin_row]
        assert receipts == [1]
        invalid = True
        clock += storefront.TTL_SECONDS + 2
        await storefront.refresh(client, origin=storefront.ORIGIN, **opts)
        assert storefront.apply_order(allowed) == allowed and receipts == [1]
        reset = True
        await storefront.refresh(client, origin=storefront.ORIGIN, **opts)
        assert storefront.apply_order(allowed) == allowed and receipts == [1, 0]


def test_decode_rejects_non_string_and_builtin_mutation():
    with pytest.raises(ValueError):
        storefront.decode(b'{"version":0,"order":["home_examples","home_menu","home_gift","home_book"]}')
    with pytest.raises(ValueError):
        storefront.decode(b'{"version":1,"order":["home_examples",{},"home_gift","home_book"]}')
