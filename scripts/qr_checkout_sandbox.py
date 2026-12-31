"""Offline QR checkout demonstration. No bank integration or real funds.

This program never accepts production credentials, accesses an account, posts a
payment, or unlocks a real order. The QR points to example.invalid, not a bank.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import secrets
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

PRODUCTS = ("menu", "gift", "video", "little_legend", "numerology", "gen_os", "omni")
CURRENCY = "UAH"
TEST_RECIPIENT = "DEMO_RECEIVER_NOT_A_BANK_ACCOUNT"


@dataclass(frozen=True)
class Invoice:
    ref: str
    product: str
    minor_units: int
    created_at: datetime
    expires_at: datetime

    @property
    def qr(self) -> str:
        return f"https://example.invalid/qr-payment-demo/{self.ref}?mode=TEST"


@dataclass(frozen=True)
class SimulatedReceipt:
    reference: str
    tx_id: str
    minor_units: int
    currency: str
    receiver: str
    status: str
    occurred_at: str
    mode: str = "TEST_ONLY"


class Sandbox:
    def __init__(self):
        self._secret = secrets.token_bytes(32)
        self._invoices: dict[str, Invoice] = {}
        self._confirmed: dict[str, str] = {}
        self._transaction_refs: dict[str, str] = {}

    def invoice(self, product: str, minor_units: int, *, now: datetime | None = None) -> Invoice:
        if product not in PRODUCTS or type(minor_units) is not int or not 1 <= minor_units <= 10_000_000:
            raise ValueError("Invalid demo invoice")
        now = now or datetime.now(UTC)
        invoice = Invoice("TEST-" + uuid4().hex, product, minor_units, now, now + timedelta(minutes=15))
        self._invoices[invoice.ref] = invoice
        return invoice

    def sign_simulation(self, receipt: SimulatedReceipt) -> str:
        payload = json.dumps(asdict(receipt), sort_keys=True, separators=(",", ":")).encode()
        return hmac.new(self._secret, payload, hashlib.sha256).hexdigest()

    def mock_receipt(self, invoice: Invoice, *, now: datetime | None = None) -> SimulatedReceipt:
        return SimulatedReceipt(invoice.ref, "TEST-TX-" + uuid4().hex, invoice.minor_units,
                                CURRENCY, TEST_RECIPIENT, "settled", (now or datetime.now(UTC)).isoformat())

    def reconcile(self, receipt: SimulatedReceipt, signature: str) -> str:
        if not hmac.compare_digest(self.sign_simulation(receipt), signature):
            return "invalid_signature"
        if receipt.mode != "TEST_ONLY" or not receipt.tx_id.startswith("TEST-TX-"):
            return "not_simulated"
        inv = self._invoices.get(receipt.reference)
        if inv is None:
            return "unknown_order"
        if receipt.receiver != TEST_RECIPIENT or receipt.currency != CURRENCY:
            return "wrong_recipient_or_currency"
        if type(receipt.minor_units) is not int or receipt.minor_units != inv.minor_units:
            return "wrong_amount"
        if receipt.status != "settled":
            return "pending"
        try:
            paid_at = datetime.fromisoformat(receipt.occurred_at)
            if paid_at.tzinfo is None or not inv.created_at <= paid_at <= inv.expires_at:
                return "manual_review_expired_or_invalid_time"
        except ValueError:
            return "manual_review_expired_or_invalid_time"
        previous = self._transaction_refs.get(receipt.tx_id)
        if previous:
            return "duplicate" if previous == inv.ref else "transaction_already_used"
        if inv.ref in self._confirmed:
            return "manual_review_duplicate_payment"
        self._transaction_refs[receipt.tx_id] = inv.ref
        self._confirmed[inv.ref] = receipt.tx_id
        return "confirmed_TEST_ONLY"

    def would_release(self, invoice: Invoice) -> bool:
        """A test assertion, not a delivery function or a production signal."""
        return invoice.ref in self._confirmed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("qr_payment_demo_output"))
    args = parser.parse_args()
    import qrcode
    from PIL import Image, ImageDraw, ImageFont

    args.out.mkdir(parents=True, exist_ok=True)
    sandbox = Sandbox()
    order = sandbox.invoice("menu", 10_000)
    receipt = sandbox.mock_receipt(order)
    attempts = []
    for label, event in [
        ("Неправильная сумма", replace(receipt, minor_units=9_900)),
        ("Поступление ожидается", replace(receipt, status="pending")),
        ("Подтверждено симулятором", receipt),
        ("Повтор уведомления", receipt),
    ]:
        attempts.append({"case": label, "result": sandbox.reconcile(event, sandbox.sign_simulation(event))})
    code = qrcode.make(order.qr).convert("RGB")
    canvas = Image.new("RGB", (max(520, code.width + 40), code.height + 120), "white")
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 25)
    except OSError:
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 25)
        except OSError:
            font = ImageFont.load_default(size=22)
    draw.text((canvas.width//2, 30), "TEST ONLY / НЕ ОПЛАЧИВАТЬ", anchor="mm", fill="#b22b2b", font=font)
    canvas.paste(code, ((canvas.width-code.width)//2, 55))
    draw.text((canvas.width//2, canvas.height-27), "Нет банковских реквизитов", anchor="mm", fill="black", font=font)
    canvas.save(args.out / "sandbox_qr.png")
    result = {"mode": "TEST_ONLY", "reference": order.ref, "mock_amount_uah": "100.00",
              "receiver": TEST_RECIPIENT, "non_payment_url": order.qr,
              "attempts": attempts, "would_release_test_order": sandbox.would_release(order)}
    (args.out / "sandbox_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
