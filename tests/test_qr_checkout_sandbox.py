from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scripts.qr_checkout_sandbox import Sandbox


def check(sandbox, receipt):
    return sandbox.reconcile(receipt, sandbox.sign_simulation(receipt))


def test_qr_is_non_payable_and_only_mock_settlement_releases():
    sandbox = Sandbox()
    order = sandbox.invoice("menu", 10000)
    assert order.qr.startswith("https://example.invalid/")
    assert "mode=TEST" in order.qr
    assert not sandbox.would_release(order)
    receipt = sandbox.mock_receipt(order)
    assert check(sandbox, replace(receipt, status="pending")) == "pending"
    assert not sandbox.would_release(order)
    assert check(sandbox, receipt) == "confirmed_TEST_ONLY"
    assert sandbox.would_release(order)
    assert check(sandbox, receipt) == "duplicate"


@pytest.mark.parametrize(("field", "value", "result"), [
    ("minor_units", 9000, "wrong_amount"),
    ("currency", "USD", "wrong_recipient_or_currency"),
    ("receiver", "different", "wrong_recipient_or_currency"),
    ("reference", "unallocated", "unknown_order"),
    ("mode", "LIVE", "not_simulated"),
    ("tx_id", "different", "not_simulated"),
])
def test_mismatched_receipts_never_release(field, value, result):
    sandbox = Sandbox()
    order = sandbox.invoice("gift", 10000)
    receipt = replace(sandbox.mock_receipt(order), **{field: value})
    assert check(sandbox, receipt) == result
    assert not sandbox.would_release(order)


def test_signature_replay_and_expiry():
    sandbox = Sandbox()
    now = datetime.now(UTC)
    first = sandbox.invoice("numerology", 10000, now=now)
    second = sandbox.invoice("little_legend", 10000, now=now)
    receipt = sandbox.mock_receipt(first, now=now)
    assert sandbox.reconcile(receipt, "bad-signature") == "invalid_signature"
    assert check(sandbox, receipt) == "confirmed_TEST_ONLY"
    assert check(sandbox, replace(receipt, reference=second.ref)) == "transaction_already_used"
    assert not sandbox.would_release(second)
    late = sandbox.mock_receipt(second, now=now+timedelta(minutes=16))
    assert check(sandbox, late) == "manual_review_expired_or_invalid_time"
    assert not sandbox.would_release(second)
