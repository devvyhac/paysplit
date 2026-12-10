"""Contract tests for the Paystack payment adapter (mock transport, no network)."""

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.port import PaymentProviderError

SECRET = "sk_test_fixture"


def _adapter(handler=None, *, app_env="test", secret=SECRET, webhook_secret="", bank=""):
    client = httpx.Client(transport=httpx.MockTransport(handler)) if handler else None
    return PaystackPaymentAdapter(
        secret_key=secret,
        webhook_secret=webhook_secret,
        preferred_bank=bank,
        app_env=app_env,
        client=client,
    )


def _dva(number="1238598672"):
    return {
        "bank": {"name": "Test Bank", "id": 24, "slug": "test-bank"},
        "account_name": "TEST-MANAGED-ACCOUNT",
        "account_number": number,
        "assigned": True,
        "currency": "NGN",
        "active": True,
        "id": 10363575,
    }


def _provision_handler(calls, *, existing=None, assign=None):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, dict(request.url.params)))
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        if request.url.path == "/customer":
            body = json.loads(request.content)
            assert body["email"] == "ada@example.com"
            return httpx.Response(
                200,
                json={"status": True, "data": {"customer_code": "CUS_x", "id": 42}},
            )
        if request.method == "GET" and request.url.path == "/dedicated_account":
            return httpx.Response(200, json={"status": True, "data": existing or []})
        if request.method == "POST" and request.url.path == "/dedicated_account":
            if assign is not None:
                return assign(request)
            assert json.loads(request.content) == {
                "customer": "CUS_x",
                "preferred_bank": "test-bank",
            }
            return httpx.Response(200, json={"status": True, "data": _dva()})
        raise AssertionError(request.url)

    return handler


def _create(adapter):
    return adapter.create_virtual_account(
        user_id="u1", email="ada@example.com", first_name="Ada", last_name="Okafor"
    )


def test_create_virtual_account_assigns_test_bank_account():
    calls: list = []
    result = _create(_adapter(_provision_handler(calls)))
    assert result.provider == "paystack"
    assert result.provider_customer_id == "CUS_x"
    assert result.provider_account_id == "10363575"
    assert (result.account_number, result.bank_name) == ("1238598672", "Test Bank")
    assert result.account_name == "TEST-MANAGED-ACCOUNT"
    assert [c[:2] for c in calls] == [
        ("POST", "/customer"),
        ("GET", "/dedicated_account"),
        ("POST", "/dedicated_account"),
    ]


def test_create_virtual_account_reuses_assigned_account_without_second_assignment():
    calls: list = []
    result = _create(_adapter(_provision_handler(calls, existing=[_dva("0123456789")])))
    assert result.account_number == "0123456789"
    assert ("POST", "/dedicated_account") not in [c[:2] for c in calls]


def test_unconfirmed_assignment_is_reported_as_outcome_unknown():
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    calls: list = []
    with pytest.raises(PaymentProviderError) as exc:
        _create(_adapter(_provision_handler(calls, assign=timeout)))
    assert exc.value.code == "PROVISIONING_OUTCOME_UNKNOWN"


def test_provider_rejection_is_a_definite_failure():
    def rejected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"status": False, "code": "feature_unavailable"},
        )

    with pytest.raises(PaymentProviderError) as exc:
        _create(_adapter(_provision_handler([], assign=rejected)))
    assert exc.value.code == "PAYMENT_PROVIDER_ERROR"
    assert not exc.value.retryable


def test_malformed_account_is_outcome_unknown():
    bad = _dva("123")
    with pytest.raises(PaymentProviderError) as exc:
        _create(
            _adapter(
                _provision_handler(
                    [], assign=lambda r: httpx.Response(200, json={"status": True, "data": bad})
                )
            )
        )
    assert exc.value.code == "PROVISIONING_OUTCOME_UNKNOWN"


def test_preferred_bank_defaults_follow_key_mode():
    assert _adapter()._dva_bank() == "test-bank"
    assert _adapter(secret="sk_live_x")._dva_bank() == "wema-bank"
    assert _adapter(bank="titan-paystack")._dva_bank() == "titan-paystack"


def test_signature_is_hmac_sha512_of_raw_body_with_secret_key():
    adapter = _adapter()
    body = b'{"event":"charge.success"}'
    good = hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()
    assert adapter.verify_webhook_signature(raw_body=body, signature=good)
    assert adapter.verify_webhook_signature(raw_body=body, signature=good.upper())
    assert not adapter.verify_webhook_signature(raw_body=body + b" ", signature=good)
    assert not adapter.verify_webhook_signature(raw_body=body, signature=None)
    assert not _adapter(secret="").verify_webhook_signature(raw_body=body, signature=good)
    override = _adapter(webhook_secret="other")
    assert not override.verify_webhook_signature(raw_body=body, signature=good)


def _notice(**data):
    base = {
        "id": 777,
        "reference": "ref_777",
        "status": "success",
        "channel": "dedicated_nuban",
        "amount": 1_000_000,
        "currency": "NGN",
        "paid_at": "2026-12-09T10:00:00.000Z",
        "authorization": {"receiver_bank_account_number": "1238598672"},
    }
    base.update(data)
    return {"event": "charge.success", "data": base}


def test_pay_in_is_verified_with_paystack_before_it_is_confirmed():
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"status": True, "data": _notice()["data"]})

    event = _adapter(handler).parse_pay_in_webhook(payload=_notice())
    assert paths == ["/transaction/verify/ref_777"]
    assert event.is_confirmed_pay_in
    assert event.provider_reference == "paystack:ref_777"
    assert event.event_key == "charge.success:777"
    assert (event.amount_kobo, event.account_number) == (1_000_000, "1238598672")


def test_pay_in_rejected_when_verification_disagrees():
    forged = dict(_notice()["data"], amount=1)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": True, "data": forged})

    with pytest.raises(PaymentProviderError) as exc:
        _adapter(handler).parse_pay_in_webhook(payload=_notice())
    assert exc.value.code == "TRANSACTION_VERIFICATION_FAILED"


def test_non_pay_in_events_are_ignored_without_provider_io():
    event = _adapter().parse_pay_in_webhook(payload=_notice(channel="card"))
    assert not event.is_confirmed_pay_in
    assert event.amount_kobo == 0


def test_simulated_pay_in_round_trips_without_provider_io_in_sandbox():
    adapter = _adapter()
    simulated = adapter.simulate_pay_in(
        account_number="1238598672", amount_kobo=250_000, reference="abc"
    )
    assert adapter.verify_webhook_signature(
        raw_body=simulated.raw_body, signature=simulated.headers["x-paystack-signature"]
    )
    event = adapter.parse_pay_in_webhook(payload=simulated.payload)
    assert event.provider_reference == "paystack:sim_abc"
    assert event.is_confirmed_pay_in and event.amount_kobo == 250_000
    assert event.account_number == "1238598672"


def test_simulation_is_refused_in_production_and_for_live_keys():
    with pytest.raises(PaymentProviderError):
        _adapter(app_env="production").simulate_pay_in(account_number="1", amount_kobo=1)
    with pytest.raises(PaymentProviderError):
        _adapter(secret="sk_live_x").simulate_pay_in(account_number="1", amount_kobo=1)


def test_transfer_webhook_normalizes_outcomes():
    adapter = _adapter()
    event = adapter.parse_transfer_webhook(
        payload={
            "event": "transfer.success",
            "data": {"reference": "ps_ref", "id": 9, "amount": 25_000, "currency": "NGN"},
        }
    )
    assert (event.outcome, event.amount_kobo, event.provider_transfer_id) == (
        "success",
        25_000,
        "9",
    )
    assert event.event_key == "transfer.success:9"
    for bad in (
        {"event": "transfer.weird", "data": {"reference": "r", "amount": 1, "currency": "NGN"}},
        {"event": "transfer.failed", "data": {"amount": 1, "currency": "NGN"}},
        {"event": "transfer.failed", "data": {"reference": "r", "amount": 1.5, "currency": "NGN"}},
    ):
        with pytest.raises(PaymentProviderError):
            adapter.parse_transfer_webhook(payload=bad)


def test_banks_are_filtered_and_cached():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path == "/bank"
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": [
                    {"name": "Access Bank", "code": "044", "slug": "access-bank", "active": True},
                    {"name": "Gone", "code": "1", "active": False},
                    {"name": "Deleted", "code": "2", "active": True, "is_deleted": True},
                    {"name": "", "code": "3"},
                ],
            },
        )

    adapter = _adapter(handler)
    assert [b.code for b in adapter.list_banks()] == ["044"]
    adapter.list_banks()
    assert calls == 1
    with pytest.raises(PaymentProviderError):
        adapter.list_banks(country="ghana")


def test_resolve_account_maps_client_errors_to_invalid_account():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["account_number"] == "0000000000":
            return httpx.Response(422, json={"status": False})
        return httpx.Response(
            200,
            json={"status": True, "data": {"account_number": "0123456789", "account_name": "ADA"}},
        )

    adapter = _adapter(handler)
    assert (
        adapter.resolve_account(account_number="0123456789", bank_code="058").account_name == "ADA"
    )
    with pytest.raises(PaymentProviderError) as exc:
        adapter.resolve_account(account_number="0000000000", bank_code="058")
    assert exc.value.code == "INVALID_BANK_ACCOUNT"


def test_local_resolution_skips_paystack_and_still_validates():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - must not run
        raise AssertionError("Paystack must not be called")

    adapter = PaystackPaymentAdapter(
        secret_key=SECRET,
        app_env="development",
        resolve_accounts_locally=True,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    resolved = adapter.resolve_account(account_number="0123456789", bank_code="001")
    assert resolved.account_name == "Test Account 6789"
    assert resolved.bank_code == "001"
    with pytest.raises(PaymentProviderError) as exc:
        adapter.resolve_account(account_number="12345", bank_code="001")
    assert exc.value.code == "INVALID_BANK_ACCOUNT"


def _listing(pages: list[list[dict]], seen: list, **meta) -> PaystackPaymentAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        page = int(request.url.params["page"])
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": pages[min(page, len(pages)) - 1],
                "meta": {"pageCount": len(pages)} | meta,
            },
        )

    return PaystackPaymentAdapter(
        secret_key="sk_test_x", client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_pay_in_records_cover_every_page_and_only_bank_transfers() -> None:
    def item(reference: str, channel: str = "dedicated_nuban") -> dict:
        return {
            "reference": reference,
            "status": "success",
            "channel": channel,
            "currency": "NGN",
            "amount": 5_000,
            "paid_at": "2026-12-01T10:00:00.000Z",
            "authorization": {"receiver_bank_account_number": "9912345678"},
        }

    seen: list = []
    adapter = _listing([[item("a"), item("card-1", "card")], [item("b")]], seen)
    since = datetime(2026, 12, 1, tzinfo=UTC)

    records = adapter.list_pay_ins(since=since, until=since + timedelta(days=1))
    assert [(r.reference, r.amount_kobo, r.account_number) for r in records] == [
        ("a", 5_000, "9912345678"),
        ("b", 5_000, "9912345678"),
    ]
    assert records[0].occurred_at == datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert [(path, query["page"]) for path, query in seen] == [
        ("/transaction", "1"),
        ("/transaction", "2"),
    ]
    assert seen[0][1] == {
        "status": "success",
        "perPage": "100",
        "page": "1",
        "from": "2026-12-01T00:00:00Z",
        "to": "2026-12-02T00:00:00Z",
    }


def test_transfer_records_map_statuses_and_refuse_a_partial_period() -> None:
    items = [
        {"reference": f"ps_{status}", "status": status, "currency": "NGN", "amount": 10}
        for status in ("success", "otp", "abandoned", "reversed")
    ]
    now = datetime.now(UTC)
    records = _listing([items], []).list_transfers(since=now, until=now)
    assert [r.status for r in records] == ["success", "processing", "failed", "reversed"]

    for adapter, code in (
        (_listing([items], [], pageCount=101), "RECONCILIATION_RANGE_TOO_LARGE"),
        (_listing([[{"currency": "NGN", "amount": 10}]], []), "PAYMENT_PROVIDER_ERROR"),
    ):
        with pytest.raises(PaymentProviderError) as error:
            adapter.list_transfers(since=now, until=now)
        assert error.value.code == code
