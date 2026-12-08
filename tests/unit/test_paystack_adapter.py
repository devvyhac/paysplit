"""Unit tests for PaystackPaymentAdapter (customer/DVA, HMAC-SHA512, parsing, simulate_pay_in)."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest

from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.port import PaymentProviderError


def _make_adapter(
    *,
    handler: Any = None,
    secret_key: str = "sk_test_123456",
    webhook_secret: str = "",
    app_env: str = "test",
) -> PaystackPaymentAdapter:
    client = httpx.Client(transport=httpx.MockTransport(handler)) if handler is not None else None
    return PaystackPaymentAdapter(
        secret_key=secret_key,
        webhook_secret=webhook_secret,
        base_url="https://api.paystack.co",
        preferred_bank="test-bank",
        app_env=app_env,
        client=client,
    )


def test_create_virtual_account_success() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/customer":
            return httpx.Response(
                200,
                json={"status": True, "data": {"customer_code": "CUS_abc123"}},
            )
        if request.url.path == "/dedicated_account":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "id": 98765,
                        "account_number": "1234567890",
                        "account_name": "Ada Okafor",
                        "currency": "NGN",
                        "bank": {"name": "Wema Bank"},
                    },
                },
            )
        return httpx.Response(404, json={"status": False})

    adapter = _make_adapter(handler=handler)
    result = adapter.create_virtual_account(
        user_id="user-1",
        email="ada@example.com",
        first_name="Ada",
        last_name="Okafor",
        phone="+2348012345678",
    )
    assert calls == [("POST", "/customer"), ("POST", "/dedicated_account")]
    assert result.provider == "paystack"
    assert result.provider_customer_id == "CUS_abc123"
    assert result.provider_account_id == "98765"
    assert result.account_number == "1234567890"
    assert result.bank_name == "Wema Bank"
    assert result.account_name == "Ada Okafor"
    assert result.currency == "NGN"


def test_create_virtual_account_maps_provider_errors() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"status": False, "message": "upstream failure"})

    adapter = _make_adapter(handler=handler)
    with pytest.raises(PaymentProviderError) as exc_info:
        adapter.create_virtual_account(
            user_id="user-1",
            email="ada@example.com",
            first_name="Ada",
            last_name="Okafor",
        )
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "PAYMENT_PROVIDER_ERROR"
    assert exc_info.value.retryable is True


def test_create_virtual_account_maps_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    adapter = _make_adapter(handler=handler)
    with pytest.raises(PaymentProviderError) as exc_info:
        adapter.create_virtual_account(
            user_id="user-1",
            email="ada@example.com",
            first_name="Ada",
            last_name="Okafor",
        )
    assert exc_info.value.status_code == 502
    assert exc_info.value.retryable is True


def test_verify_webhook_signature_uses_webhook_secret_or_secret_key() -> None:
    body = b'{"event":"charge.success"}'
    sig_from_sk = hmac.new(b"sk_test_123456", body, hashlib.sha512).hexdigest()
    sig_from_wh = hmac.new(b"whsec_override", body, hashlib.sha512).hexdigest()

    fallback_adapter = _make_adapter(secret_key="sk_test_123456", webhook_secret="")
    assert fallback_adapter.verify_webhook_signature(raw_body=body, signature=sig_from_sk) is True
    assert fallback_adapter.verify_webhook_signature(raw_body=body, signature="bad") is False
    assert fallback_adapter.verify_webhook_signature(raw_body=body, signature=None) is False

    override_adapter = _make_adapter(secret_key="sk_test_123456", webhook_secret="whsec_override")
    assert override_adapter.verify_webhook_signature(raw_body=body, signature=sig_from_wh) is True
    assert override_adapter.verify_webhook_signature(raw_body=body, signature=sig_from_sk) is False


def test_parse_pay_in_webhook_confirmed_and_ignored() -> None:
    adapter = _make_adapter()
    confirmed = adapter.parse_pay_in_webhook(
        payload={
            "id": "evt_101",
            "event": "charge.success",
            "data": {
                "id": 9001,
                "status": "success",
                "reference": "ref_payin_01",
                "amount": 600_000_00,
                "currency": "NGN",
                "channel": "dedicated_nuban",
                "paid_at": "2026-12-08T10:00:00Z",
                "authorization": {"receiver_bank_account_number": "1234567890"},
            },
        }
    )
    assert confirmed.is_confirmed_pay_in is True
    assert confirmed.event_key == "evt_101"
    assert confirmed.provider_reference == "ref_payin_01"
    assert confirmed.account_number == "1234567890"
    assert confirmed.amount_kobo == 600_000_00
    assert confirmed.currency == "NGN"

    ignored = adapter.parse_pay_in_webhook(
        payload={
            "id": "evt_102",
            "event": "transfer.success",
            "data": {"id": 9002, "status": "success", "reference": "trf_1"},
        }
    )
    assert ignored.is_confirmed_pay_in is False


def test_parse_pay_in_webhook_rejects_non_positive_or_float_amount() -> None:
    adapter = _make_adapter()
    with pytest.raises(PaymentProviderError) as exc_info:
        adapter.parse_pay_in_webhook(
            payload={
                "id": "evt_bad",
                "event": "charge.success",
                "data": {
                    "status": "success",
                    "reference": "ref_bad",
                    "amount": 100.5,
                    "channel": "dedicated_nuban",
                    "authorization": {"receiver_bank_account_number": "1234567890"},
                },
            }
        )
    assert exc_info.value.code == "INVALID_WEBHOOK_PAYLOAD"


def test_simulate_pay_in_builds_signed_payload_and_blocks_production() -> None:
    adapter = _make_adapter(secret_key="sk_test_sim", app_env="test")
    sim = adapter.simulate_pay_in(
        account_number="1234567890",
        amount_kobo=500_000,
        currency="NGN",
        reference="ref_sim_01",
    )
    assert sim.provider == "paystack"
    assert sim.headers["X-Paystack-Signature"] == sim.signature
    assert adapter.verify_webhook_signature(raw_body=sim.raw_body, signature=sim.signature) is True
    parsed = adapter.parse_pay_in_webhook(payload=json.loads(sim.raw_body.decode("utf-8")))
    assert parsed.is_confirmed_pay_in is True
    assert parsed.provider_reference == "ref_sim_01"
    assert parsed.amount_kobo == 500_000

    prod_adapter = _make_adapter(secret_key="sk_live_prod", app_env="production")
    with pytest.raises(PaymentProviderError) as exc_info:
        prod_adapter.simulate_pay_in(account_number="1234567890", amount_kobo=500_000)
    assert exc_info.value.code == "SIMULATION_FORBIDDEN"


def test_list_banks_caches_for_15_minutes_and_clears() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": [
                    {
                        "name": "Access Bank",
                        "code": "044",
                        "slug": "access-bank",
                        "currency": "NGN",
                        "active": True,
                    },
                    {
                        "name": "Old Bank",
                        "code": "998",
                        "slug": "old-bank",
                        "currency": "NGN",
                        "active": False,
                    },
                ],
            },
        )

    adapter = _make_adapter(handler=handler)
    first = adapter.list_banks(country="nigeria")
    second = adapter.list_banks(country="nigeria")
    assert len(calls) == 1
    assert len(first) == 1
    assert first[0].code == "044"
    assert second == first

    adapter.clear_bank_cache()
    third = adapter.list_banks(country="nigeria")
    assert len(calls) == 2
    assert third == first


def test_list_banks_maps_outage_to_retryable_502() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"status": False})

    adapter = _make_adapter(handler=handler)
    with pytest.raises(PaymentProviderError) as exc_info:
        adapter.list_banks()
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "PAYMENT_PROVIDER_ERROR"
    assert exc_info.value.retryable is True


def test_resolve_account_success_and_error_mapping() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        acct = request.url.params.get("account_number")
        if acct == "0123456789":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "account_number": "0123456789",
                        "account_name": "ADA OKAFOR",
                    },
                },
            )
        if acct == "0000000000":
            return httpx.Response(
                422,
                json={"status": False, "message": "Could not resolve account name"},
            )
        return httpx.Response(502, json={"status": False})

    adapter = _make_adapter(handler=handler)
    resolved = adapter.resolve_account(account_number="0123456789", bank_code="058")
    assert resolved.account_number == "0123456789"
    assert resolved.account_name == "ADA OKAFOR"
    assert resolved.bank_code == "058"

    with pytest.raises(PaymentProviderError) as invalid_exc:
        adapter.resolve_account(account_number="0000000000", bank_code="058")
    assert invalid_exc.value.status_code == 400
    assert invalid_exc.value.code == "INVALID_BANK_ACCOUNT"
    assert invalid_exc.value.retryable is False

    with pytest.raises(PaymentProviderError) as outage_exc:
        adapter.resolve_account(account_number="1111111111", bank_code="058")
    assert outage_exc.value.status_code == 502
    assert outage_exc.value.code == "PAYMENT_PROVIDER_ERROR"
    assert outage_exc.value.retryable is True
