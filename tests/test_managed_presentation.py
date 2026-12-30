from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.handlers import menu, start
from app.bot.keyboards import add_wayforpay_option, get_payment_keyboard
from app.services import managed_presentation as managed
from app.services.bot_control_contract import DOMAIN, PATH, RECEIPT, empty_content, encode


def payload():
    value = empty_content()
    value["locales"]["ru"].update(
        home_menu="Новое меню", home_headline="Витрина & подарки", home_intro="Описание",
        meal_title="Выберите приём пищи", mood_title="Выберите стиль", appearance_title="Внешний вид",
        payment_card="Выбрать оплату",
    )
    value["wayforpay_first"] = True
    value["bold_headline"] = False
    return value


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(managed, "_cached", None)


@pytest.mark.asyncio
async def test_signed_payload_receipt_expiry_and_zero(monkeypatch):
    secret = "a" * 64
    clock = 100
    monkeypatch.setattr(managed.time, "monotonic", lambda: clock)
    state = {"version": 4, "content": payload()}
    corrupt = False
    unavailable = False
    receipts = []

    def transport(request):
        if request.method == "POST":
            body = request.content
            assert request.headers["X-Signature"] == hmac.digest(
                secret.encode(), RECEIPT + request.headers["X-Timestamp"].encode() + b"\n" + body, "sha256",
            ).hex()
            obj = json.loads(body)
            assert obj["digest"] == hashlib.sha256(encode(state)).hexdigest()
            assert obj["inventory"] == {"wayforpay": "test", "mono": "missing", "portmone": "configured", "stars": "local"}
            receipts.append(obj["version"])
            return httpx.Response(204)
        assert request.url.path == PATH
        nonce = request.headers["X-Nonce"]
        intent = f"GET\n{PATH}\n{request.headers['X-Timestamp']}\n{nonce}\n123".encode()
        assert request.headers["X-Signature"] == hmac.digest(secret.encode(), intent, "sha256").hex()
        if unavailable:
            return httpx.Response(503)
        raw = encode(state)
        mac = hmac.digest(secret.encode(), DOMAIN + nonce.encode() + b"\n" + raw, "sha256").hex()
        return httpx.Response(200, content=raw, headers={"X-Presentation-Signature": "z" if corrupt else mac})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        opts = dict(key="food_porn", secret=secret, telegram_id=123,
                    inventory={"wayforpay": "test", "mono": "missing", "portmone": "configured", "stars": "local"})
        await managed.refresh(client, origin="https://other.invalid", **opts)
        assert not receipts and managed.current() is None
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert receipts == [4]
        assert managed.label("ru", "home_menu") == "Новое меню"
        assert managed.label("en", "home_menu") == ""
        corrupt = True
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert receipts == [4] and managed.current()
        corrupt = False
        state["content"]["password"] = "wrong"
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert receipts == [4] and managed.current()
        unavailable = True
        clock += managed.TTL_SECONDS
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert managed.current() is None
        unavailable = False
        state = {"version": 0, "content": empty_content()}
        await managed.refresh(client, origin=managed.ORIGIN, **opts)
        assert receipts == [4, 0] and managed.current() is None


def test_labels_only_affect_visible_button_and_preserve_test_mark(monkeypatch):
    monkeypatch.setattr(managed, "_cached", (payload(), managed.time.monotonic()))
    first = InlineKeyboardButton(text="old · 🧪 TEST", callback_data="prod_food_porn")
    admin = InlineKeyboardButton(text="Admin", callback_data="admin_home")
    rows = managed.apply_home_labels([[first], [admin]], "ru")
    assert rows[0][0].text == "🍽 Новое меню · 🧪 TEST"
    assert rows[0][0].callback_data == first.callback_data
    assert rows[1][0] == admin
    assert first.text == "old · 🧪 TEST"
    copy = start._storefront_text("ru", InlineKeyboardMarkup(inline_keyboard=rows))
    assert copy == "Витрина &amp; подарки\n\nОписание"
    copy = start._storefront_text("en", InlineKeyboardMarkup(inline_keyboard=rows))
    assert "Витрина" not in copy and "favorite dishes" in copy
    assert "Витрина" not in start._storefront_text("ru", InlineKeyboardMarkup(inline_keyboard=[[admin]]))


@pytest.mark.asyncio
async def test_actual_menu_stage_uses_managed_title_without_changing_callback(monkeypatch):
    monkeypatch.setattr(managed, "_cached", (payload(), managed.time.monotonic()))
    message = Mock(answer=AsyncMock())
    monkeypatch.setattr(menu, "get_settings", lambda: Mock(menu_kids_enabled=False))
    state = Mock(set_state=AsyncMock(), update_data=AsyncMock())
    await menu.begin_menu_setup(message, state, Mock(), language="ru")
    assert "Выберите приём пищи" in message.answer.call_args.args[0]
    buttons = message.answer.call_args.kwargs["reply_markup"].inline_keyboard
    assert [row[0].callback_data for row in buttons] == ["menu_new:breakfast", "menu_new:dinner", "back_to_products"]
    await menu._show_menu_mood(message, 456, language="ru")
    assert "Выберите стиль" in message.answer.call_args.args[0]


def test_wayforpay_order_and_caption_preserve_existing_invoice_and_test(monkeypatch):
    monkeypatch.setattr(managed, "_cached", (payload(), managed.time.monotonic()))
    original = get_payment_keyboard(17, "https://pay.mbnk.biz/example", "ru", provider="mono", amount="500")
    result = add_wayforpay_option(
        original, product="menu", reference_id=17, payment_id=7,
        checkout_url="https://example.invalid/existing-checkout", amount="5.00", language="ru", test_mode=True,
    )
    rows = result.inline_keyboard
    assert rows[0][0].url == "https://example.invalid/existing-checkout"
    assert rows[0][0].text == "🧪 ТЕСТ · 💳 Выбрать оплату · WayForPay · 5.00 UAH"
    assert rows[1][0].callback_data == "check_wayforpay:7"
    assert rows[2][0] == original.inline_keyboard[0][0]
    assert rows[-1][0].callback_data == "back_to_products"



def test_payment_inventory_only_reports_known_settings_without_credentials():
    from app.config import Settings

    settings = Settings(_env_file=None, public_base_url="https://example.test",
                        wayforpay_test_mode=True, mono_token="sensitive-test-value")
    inventory = managed.payment_inventory(settings)
    assert inventory["wayforpay"] == "test"
    assert inventory["mono"] == "configured"
    assert inventory["stars"] == "local"
    assert "sensitive" not in repr(inventory)
