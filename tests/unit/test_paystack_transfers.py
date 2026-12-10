"""Paystack payout adapter behaviour against a mocked HTTP transport."""

import json

import httpx
import pytest

from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.port import PaymentProviderError

ROUTING = {"bank_code": "058", "account_number": "0123456789", "account_name": "Ada Obi"}
REF = "ps_" + "a" * 32


def _adapter(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return PaystackPaymentAdapter(secret_key="sk_test_x", client=client, app_env="development")


def _ok(data):
    return httpx.Response(200, json={"status": True, "message": "ok", "data": data})


def test_transfer_creates_recipient_then_sends_with_reference():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append((request.method, request.url.path, body))
        if request.url.path == "/transferrecipient":
            return _ok({"recipient_code": "RCP_1"})
        return _ok({"id": 77, "reference": REF, "status": "pending"})

    result = _adapter(handler).transfer(
        reference=REF, amount_kobo=25_000, currency="NGN", routing=ROUTING
    )
    assert [c[1] for c in calls] == ["/transferrecipient", "/transfer"]
    assert calls[0][2]["account_number"] == "0123456789"
    assert calls[1][2] == {
        "source": "balance",
        "amount": 25_000,
        "recipient": "RCP_1",
        "reference": REF,
        "reason": "PaySplit salary split",
    }
    assert (result.status, result.provider_transfer_id) == ("processing", "77")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("success", "success"),
        ("failed", "failed"),
        ("reversed", "reversed"),
        ("otp", "processing"),
        ("queued", "processing"),
        ("pending", "processing"),
    ],
)
def test_verify_maps_statuses(raw, expected):
    adapter = _adapter(lambda r: _ok({"id": 1, "reference": REF, "status": raw}))
    assert adapter.verify_transfer(reference=REF).status == expected


def test_provider_rejection_is_a_definite_failure():
    def handler(request):
        if request.url.path == "/transferrecipient":
            return _ok({"recipient_code": "RCP_1"})
        return httpx.Response(400, json={"status": False, "message": "Insufficient balance"})

    result = _adapter(handler).transfer(
        reference=REF, amount_kobo=25_000, currency="NGN", routing=ROUTING
    )
    assert result.status == "failed"


def test_server_error_is_ambiguous_not_failed():
    def handler(request):
        if request.url.path == "/transferrecipient":
            return _ok({"recipient_code": "RCP_1"})
        return httpx.Response(503)

    with pytest.raises(PaymentProviderError) as exc:
        _adapter(handler).transfer(
            reference=REF, amount_kobo=25_000, currency="NGN", routing=ROUTING
        )
    assert exc.value.retryable


def test_verify_unknown_reference_raises_not_found():
    adapter = _adapter(lambda r: httpx.Response(404, json={"status": False}))
    with pytest.raises(PaymentProviderError) as exc:
        adapter.verify_transfer(reference=REF)
    assert exc.value.code == "TRANSFER_NOT_FOUND"
