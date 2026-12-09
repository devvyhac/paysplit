"""Contract tests for the Flutterwave v3 payment adapter."""

import json

import httpx
import pytest

from paysplit.adapters.payment.flutterwave import FlutterwavePaymentAdapter
from paysplit.adapters.payment.port import PaymentProviderError


def _make_adapter(handler=None, *, app_env="test", webhook_secret="test-webhook"):
    client = httpx.Client(transport=httpx.MockTransport(handler)) if handler else None
    return FlutterwavePaymentAdapter(
        secret_key="FLWSECK_TEST-example",
        webhook_secret=webhook_secret,
        app_env=app_env,
        client=client,
    )


def test_transfer_webhook_parses_success_without_provider_io():
    adapter = _make_adapter()
    event = adapter.parse_transfer_webhook(
        payload={
            "event": "transfer.completed",
            "event_id": "evt-1",
            "data": {
                "reference": "ps_reference",
                "status": "successful",
                "id": 123,
                "amount": "250.00",
                "currency": "NGN",
            },
        }
    )
    assert event.provider == "flutterwave"
    assert event.event_key == "evt-1"
    assert event.reference == "ps_reference"
    assert event.outcome == "success"
    assert event.amount_kobo == 25_000
    assert event.currency == "NGN"
    assert event.provider_transfer_id == "123"


def test_transfer_webhook_rejects_missing_reference_or_unknown_state():
    adapter = _make_adapter()
    for payload in (
        {"data": {"status": "successful"}},
        {
            "data": {
                "reference": "ps_reference",
                "status": "unrecognized",
                "amount": 100,
                "currency": "NGN",
            }
        },
    ):
        with pytest.raises(PaymentProviderError):
            adapter.parse_transfer_webhook(payload=payload)


@pytest.mark.parametrize("id_type", ["bvn", "nin"])
def test_creates_permanent_account_with_verified_identity(id_type):
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/v3/virtual-account-numbers"
        assert request.headers["Authorization"] == "Bearer FLWSECK_TEST-example"
        assert json.loads(request.content) == {
            "email": "ada@example.com",
            "firstname": "Ada",
            "lastname": "Okafor",
            "narration": "Ada Okafor",
            "currency": "NGN",
            "is_permanent": True,
            "tx_ref": "paysplit-salary-fixture",
            id_type: "12345678901",
            "phonenumber": "+2348012345678",
        }
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "account_number": "0123456789",
                    "bank_name": "Flutterwave MFB",
                    "note": "Please make a bank transfer to Ada Okafor",
                    "order_ref": "URF_1234",
                    "expiry_date": "N/A",
                },
            },
        )

    account = _make_adapter(handler).create_virtual_account(
        user_id="user",
        email="ada@example.com",
        first_name="Ada",
        last_name="Okafor",
        phone="+2348012345678",
        account_reference="paysplit-salary-fixture",
        identity=(id_type, "12345678901"),
    )
    assert account.provider == "flutterwave"
    assert account.provider_account_id == "URF_1234"
    assert account.account_number == "0123456789"
    assert account.account_name == "Ada Okafor"


def test_active_sandbox_account_uses_requested_name_when_response_has_only_mock_note():
    def handler(request):
        assert json.loads(request.content)["narration"] == "Ada Okafor"
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "account_number": "0123456789",
                    "account_status": "active",
                    "bank_name": "Sandbox Bank",
                    "order_ref": "URF_mock",
                    "note": "Mock note",
                    "expiry_date": "N/A",
                },
            },
        )

    account = _make_adapter(handler).create_virtual_account(
        user_id="user",
        email="ada@example.com",
        first_name="Ada",
        last_name="Okafor",
        account_reference="paysplit-salary-fixture",
        identity=("bvn", "12345678901"),
    )
    assert account.account_name == "Ada Okafor"


def test_ambiguous_create_failure_requires_reconciliation():
    def handler(request):
        raise httpx.ReadTimeout("timeout", request=request)

    with pytest.raises(PaymentProviderError, match="Contact support") as error:
        _make_adapter(handler).create_virtual_account(
            user_id="user",
            email="ada@example.com",
            first_name="Ada",
            last_name="Okafor",
            account_reference="paysplit-salary-fixture",
            identity=("bvn", "12345678901"),
        )
    assert error.value.code == "PROVISIONING_OUTCOME_UNKNOWN"


def test_webhook_requires_separate_flutterwave_secret():
    adapter = _make_adapter()
    assert adapter.verify_webhook_signature(raw_body=b"{}", signature="test-webhook")
    assert not adapter.verify_webhook_signature(raw_body=b"{}", signature="FLWSECK_TEST-example")
    assert not _make_adapter(webhook_secret="").verify_webhook_signature(
        raw_body=b"{}", signature="FLWSECK_TEST-example"
    )


@pytest.mark.parametrize("amount", ["6500.09", "6500.001", "NaN", "-1"])
def test_pay_in_uses_verified_reference_and_exact_ngn_amount(amount):
    notice = {
        "id": 9001,
        "tx_ref": "paysplit-salary-fixture",
        "amount": 1,
        "currency": "NGN",
        "payment_type": "bank_transfer",
        "status": "successful",
    }

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/v3/transactions/9001/verify"
        return httpx.Response(200, json={"status": "success", "data": {**notice, "amount": amount}})

    adapter = _make_adapter(handler)
    payload = {"event": "charge.completed", "data": notice}
    if amount != "6500.09":
        with pytest.raises(PaymentProviderError, match="Invalid NGN"):
            adapter.parse_pay_in_webhook(payload=payload)
    else:
        payment = adapter.parse_pay_in_webhook(payload=payload)
        assert payment.is_confirmed_pay_in
        assert payment.provider_reference == "flutterwave:9001"
        assert payment.account_reference == "paysplit-salary-fixture"
        assert payment.amount_kobo == 650009


def test_simulates_pay_in_and_blocks_simulation_in_production():
    adapter = _make_adapter()
    simulated = adapter.simulate_pay_in(account_number="0123456789", amount_kobo=10059)
    assert simulated.headers["verif-hash"] == simulated.signature
    event = adapter.parse_pay_in_webhook(payload=simulated.payload)
    assert event.amount_kobo == 10059
    assert event.account_number == "0123456789"
    with pytest.raises(PaymentProviderError) as error:
        _make_adapter(app_env="production").simulate_pay_in(
            account_number="0123456789", amount_kobo=10059
        )
    assert error.value.code == "SIMULATION_FORBIDDEN"


def test_list_banks_caches_for_15_minutes_and_clears() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/banks/NG"
        calls.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "status": "success",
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
        assert request.method == "POST"
        assert request.url.path == "/v3/accounts/resolve"
        body = json.loads(request.content)
        assert body["account_bank"] == "058"
        acct = body["account_number"]
        if acct == "0123456789":
            return httpx.Response(
                200,
                json={
                    "status": "success",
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
