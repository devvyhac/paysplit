"""Input validation, rule safety and security hygiene (PRD audit gaps 15-18, 23 and 25)."""

from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import make_test_settings
from tests.fakes import FakePaymentProvider
from tests.integration.test_wallets_beneficiaries import _auth_headers, _create_user

from paysplit.adapters.email.port import EmailDeliveryError, EmailSendResult
from paysplit.common.middleware import MAX_BODY_BYTES
from paysplit.common.monitoring import configure_sentry
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.rules.models import SplitRule
from paysplit.worker import Job, run_once

RULES = "/api/v1/rules"
WALLETS = "/api/v1/wallets"
BENEFICIARIES = "/api/v1/beneficiaries"


@pytest.fixture
def api(pg_session_factory):
    settings = make_test_settings()
    app = create_app(settings)
    app.state.payment_provider = FakePaymentProvider()
    owner = _create_user(pg_session_factory, email="validation@example.com")
    with pg_session_factory.begin() as session:
        session.add(
            KycVerification(
                user_id=owner.id,
                provider="didit",
                overall_status="approved",
                id_type="bvn",
                identifier_encrypted="fixture",
                identifier_last4="1234",
                tier="verified",
            )
        )
    headers = _auth_headers(owner, settings.JWT_SECRET)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, owner, headers
    finally:
        app.state.engine.dispose()


def _code(response, status):
    assert response.status_code == status, response.text
    return response.json()["error"]["code"]


def _wallet(client, headers, name="Rent"):
    response = client.post(WALLETS, headers=headers, json={"name": name, "category": "rent"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _beneficiary(client, headers, **extra):
    body = {
        "name": "Mum",
        "category": "family",
        "bank_code": "058",
        "account_number": "0123456789",
    } | extra
    return client.post(BENEFICIARIES, headers=headers, json=body)


def _rule(client, headers, *, value=8_000, method="percentage", wallet_id=None, activate=True):
    wallet_id = wallet_id or _wallet(client, headers)
    response = client.post(
        RULES,
        headers=headers,
        json={
            "name": "Share",
            "destination_type": "wallet",
            "wallet_id": wallet_id,
            "method": method,
            "value": value,
            "priority": 1,
        },
    )
    assert response.status_code == 201, response.text
    url = f"{RULES}/{response.json()['id']}"
    if activate:
        assert client.post(f"{url}/activate", headers=headers).status_code == 200
    return url


def _prompts(client, headers):
    response = client.get("/api/v1/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    return {prompt["code"]: prompt["message"] for prompt in response.json()["prompts"]}


# ----------------------------------------------------------------- finished email jobs


class _Mail:
    provider_name = "stub"

    def __init__(self, *, fail: bool = False, retryable: bool = False) -> None:
        self.sent = []
        self.fail = fail
        self.retryable = retryable

    def send(self, message):
        self.sent.append(message)
        if self.fail:
            raise EmailDeliveryError("rejected", retryable=self.retryable)
        return EmailSendResult(provider="stub", provider_message_id="msg-1")


def _email_job(session_factory, template):
    with session_factory() as session:
        jobs = session.scalars(select(Job).where(Job.job_type == "send_email")).all()
        return next(job for job in jobs if job.payload["template"] == template)


@pytest.mark.parametrize(("fail", "status"), [(False, "completed"), (True, "dead_letter")])
def test_reset_token_is_purged_once_the_email_job_is_finished(
    api, pg_session_factory, fail, status
):
    client, owner, _headers = api
    client.post("/api/v1/auth/forgot-password", json={"email": owner.email})
    queued = _email_job(pg_session_factory, "password_reset")
    assert "reset-password?token=" in queued.payload["text"]

    mail = _Mail(fail=fail)
    run_once(pg_session_factory, mail)

    assert "reset-password?token=" in mail.sent[0].text
    job = _email_job(pg_session_factory, "password_reset")
    assert job.status == status
    assert "token=" not in json.dumps(job.payload)
    assert job.payload["to"] == owner.email


def test_a_reset_email_awaiting_retry_keeps_its_body(api, pg_session_factory):
    client, owner, _headers = api
    client.post("/api/v1/auth/forgot-password", json={"email": owner.email})

    run_once(pg_session_factory, _Mail(fail=True, retryable=True))

    job = _email_job(pg_session_factory, "password_reset")
    assert job.status == "pending"
    assert "token=" in job.payload["text"]


def test_verification_link_and_code_are_purged_too(api, pg_session_factory):
    client, _owner, _headers = api
    registered = client.post(
        "/api/v1/auth/register",
        json={
            "email": "new-person@example.com",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
            "first_name": "New",
            "last_name": "Person",
        },
    )
    assert registered.status_code in (200, 201, 202), registered.text

    run_once(pg_session_factory, _Mail())

    job = _email_job(pg_session_factory, "email_verify")
    assert job.status == "completed"
    assert {"html", "text"}.isdisjoint(job.payload)


# --------------------------------------------------------------------------- 500s


def test_values_the_database_cannot_hold_are_validation_errors(api):
    client, _owner, headers = api
    for body in (
        {"name": "Big", "category": "rent", "target_amount_kobo": 2**63},
        {"name": "Big", "category": "rent", "target_amount_kobo": 10**30},
        {"name": "Nul\x00", "category": "rent"},
        {"name": "Fine", "category": "rent", "description": "a\x00b"},
        {"name": "Surrogate \ud800", "category": "rent"},
    ):
        response = client.post(
            WALLETS,
            headers=headers | {"Content-Type": "application/json"},
            content=json.dumps(body),
        )
        assert _code(response, 422) == "VALIDATION_ERROR", body
    largest = client.post(
        WALLETS,
        headers=headers,
        json={"name": "Max", "category": "rent", "target_amount_kobo": 2**63 - 1},
    )
    assert largest.status_code == 201, largest.text
    patched = client.patch(
        f"{WALLETS}/{largest.json()['id']}", headers=headers, json={"name": "x\x00"}
    )
    assert _code(patched, 422) == "VALIDATION_ERROR"
    searched = client.get("/api/v1/transactions?q=a%00b", headers=headers)
    assert _code(searched, 422) == "VALIDATION_ERROR"


def test_an_unexpected_error_carries_its_request_id(api, monkeypatch):
    client, _owner, headers = api

    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("paysplit.modules.wallets.service.list_wallets", broken)
    request_id = str(uuid.uuid4())

    response = client.get(WALLETS, headers=headers | {"X-Request-ID": request_id})

    assert _code(response, 500) == "INTERNAL_SERVER_ERROR"
    assert response.json()["error"]["request_id"] == request_id
    assert response.headers["X-Request-ID"] == request_id
    assert "Strict-Transport-Security" in response.headers


# ------------------------------------------------------------------ over-allocation


def test_active_percentages_cannot_be_raised_above_100(api):
    client, _owner, headers = api
    first = _rule(client, headers, value=8_000)
    second = _rule(client, headers, value=8_000, activate=False)

    refused = client.post(f"{second}/activate", headers=headers)

    assert _code(refused, 409) == "RULES_OVER_ALLOCATED"
    assert "80%" in refused.json()["error"]["message"]
    # Exactly 100% is allowed, and fixed amounts are not part of the total.
    assert client.patch(second, headers=headers, json={"value": 2_000}).status_code == 200
    assert client.post(f"{second}/activate", headers=headers).status_code == 200
    _rule(client, headers, value=5_000_000, method="fixed")
    raised = client.patch(second, headers=headers, json={"value": 2_001})
    assert _code(raised, 409) == "RULES_OVER_ALLOCATED"
    # Resume is checked like activation.
    assert client.post(f"{second}/pause", headers=headers).status_code == 200
    assert client.patch(first, headers=headers, json={"value": 9_000}).status_code == 200
    assert _code(client.post(f"{second}/resume", headers=headers), 409) == "RULES_OVER_ALLOCATED"


def test_a_fixed_rule_cannot_become_a_percentage_above_the_total(api):
    client, _owner, headers = api
    _rule(client, headers, value=9_000)
    fixed = _rule(client, headers, value=5_000, method="fixed")

    changed = client.patch(fixed, headers=headers, json={"method": "percentage"})

    assert _code(changed, 409) == "RULES_OVER_ALLOCATED"


def test_concurrent_activations_cannot_both_pass(api, pg_session_factory):
    client, _owner, headers = api
    urls = [_rule(client, headers, value=8_000, activate=False) for _ in range(2)]

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(
            pool.map(lambda u: client.post(f"{u}/activate", headers=headers).status_code, urls)
        )

    assert codes == [200, 409]


def test_rules_already_above_100_keep_running_and_are_pointed_out(api, pg_session_factory):
    client, owner, headers = api
    first = _rule(client, headers, value=8_000)
    second = _rule(client, headers, value=8_000, activate=False)
    with pg_session_factory.begin() as session:
        session.get(SplitRule, uuid.UUID(second.rsplit("/", 1)[1])).status = "active"

    assert "160%" in _prompts(client, headers)["rules_over_allocated"]
    # Nothing is paused behind the owner's back, and changes that do not raise the total work.
    for change in ({"name": "Renamed"}, {"priority": 2}, {"value": 7_000}):
        assert client.patch(first, headers=headers, json=change).status_code == 200, change
    assert client.get(second, headers=headers).json()["status"] == "active"
    raised = client.patch(first, headers=headers, json={"value": 7_500})
    assert _code(raised, 409) == "RULES_OVER_ALLOCATED"
    assert client.patch(first, headers=headers, json={"value": 2_000}).status_code == 200
    assert "rules_over_allocated" not in _prompts(client, headers)


# ---------------------------------------------------------------- removed destinations


def test_removing_a_destination_pauses_its_rule(api, pg_session_factory):
    client, owner, headers = api
    wallet_id = _wallet(client, headers)
    wallet_rule = _rule(client, headers, value=1_000, wallet_id=wallet_id)
    beneficiary = _beneficiary(client, headers)
    assert beneficiary.status_code == 201, beneficiary.text
    beneficiary_id = beneficiary.json()["id"]
    created = client.post(
        RULES,
        headers=headers,
        json={
            "name": "Mum",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary_id,
            "method": "fixed",
            "value": 1_000,
            "priority": 2,
        },
    )
    beneficiary_rule = f"{RULES}/{created.json()['id']}"
    assert client.post(f"{beneficiary_rule}/activate", headers=headers).status_code == 200
    assert "review_paused_rules" not in _prompts(client, headers)

    assert client.delete(f"{WALLETS}/{wallet_id}", headers=headers).status_code == 200
    assert client.delete(f"{BENEFICIARIES}/{beneficiary_id}", headers=headers).status_code == 200

    for url in (wallet_rule, beneficiary_rule):
        assert client.get(url, headers=headers).json()["status"] == "paused"
        assert client.post(f"{url}/resume", headers=headers).status_code == 404
    assert "review_paused_rules" in _prompts(client, headers)
    with pg_session_factory() as session:
        paused = session.scalars(
            select(AuditLog).where(AuditLog.action == "split_rule.paused")
        ).all()
        assert [entry.metadata_json["reason"] for entry in paused] == ["destination_removed"] * 2
    # The owner can point the paused rule somewhere else.
    moved = client.patch(
        wallet_rule, headers=headers, json={"wallet_id": _wallet(client, headers, "New")}
    )
    assert moved.status_code == 200, moved.text
    assert client.post(f"{wallet_rule}/resume", headers=headers).status_code == 200


def test_removing_a_destination_leaves_a_draft_rule_alone(api):
    client, _owner, headers = api
    wallet_id = _wallet(client, headers)
    draft = _rule(client, headers, wallet_id=wallet_id, activate=False)

    assert client.delete(f"{WALLETS}/{wallet_id}", headers=headers).status_code == 200

    assert client.get(draft, headers=headers).json()["status"] == "draft"


# ------------------------------------------------------------------------ bank names


def test_bank_name_comes_from_the_bank_list(api, pg_session_factory):
    client, _owner, headers = api
    created = _beneficiary(client, headers, bank_name="Totally Real Bank")
    assert created.status_code == 201, created.text
    assert created.json()["bank_name"] == "Guaranty Trust Bank"
    url = f"{BENEFICIARIES}/{created.json()['id']}"

    renamed = client.patch(url, headers=headers, json={"bank_name": "Totally Real Bank"})
    assert renamed.json()["bank_name"] == "Guaranty Trust Bank"
    moved = client.patch(url, headers=headers, json={"bank_code": "044"})
    assert moved.json()["bank_name"] == "Access Bank"

    unknown = _beneficiary(client, headers, bank_code="000")
    assert _code(unknown, 400) == "UNKNOWN_BANK"
    assert _code(client.patch(url, headers=headers, json={"bank_code": "000"}), 400) == (
        "UNKNOWN_BANK"
    )
    with pg_session_factory() as session:
        assert [b.bank_name for b in session.scalars(select(Beneficiary))] == ["Access Bank"]


# ------------------------------------------------------------- headers and body size


def test_responses_ask_browsers_to_stay_on_https(api):
    client, *_ = api
    header = client.get("/health/live").headers["Strict-Transport-Security"]
    assert header == "max-age=31536000; includeSubDomains"


def test_oversized_bodies_are_refused_with_or_without_a_declared_length(api):
    client, _owner, headers = api
    headers = headers | {"Content-Type": "application/json"}
    big = b'{"name": "' + b"a" * MAX_BODY_BYTES + b'"}'

    declared = client.post(WALLETS, headers=headers, content=big)
    chunked = client.post(
        WALLETS, headers=headers, content=(big[i : i + 65_536] for i in range(0, len(big), 65_536))
    )

    for response in (declared, chunked):
        assert _code(response, 413) == "REQUEST_TOO_LARGE"
        assert response.headers["X-Request-ID"] == response.json()["error"]["request_id"]
        assert "Strict-Transport-Security" in response.headers
    small_chunked = client.post(
        WALLETS, headers=headers, content=iter([b'{"name": "A", ', b'"category": "rent"}'])
    )
    assert small_chunked.status_code == 201, small_chunked.text


@pytest.mark.parametrize("path", ["/api/v1/kyc/start", "/api/v1/kyc/liveness"])
def test_the_largest_allowed_selfie_still_gets_through(api, path):
    client, _owner, headers = api
    # Every "/" escaped, as some JSON encoders do, on top of the schema's largest selfie.
    selfie = ("a" * 63 + "\\/") * (5_000_000 // 64)
    body = '{"selfie_image": "' + selfie + '"'
    body += ', "id_type": "bvn", "identifier": "12345678901"}' if path.endswith("start") else "}"

    response = client.post(
        path, headers=headers | {"Content-Type": "application/json"}, content=body.encode()
    )

    # Past the size limit and the schema, so the answer is the KYC service's own.
    assert response.status_code < 500, response.text[:300]
    code = response.json().get("error", {}).get("code")
    assert code not in ("REQUEST_TOO_LARGE", "VALIDATION_ERROR"), response.text[:300]


# ------------------------------------------------------------------------------ Sentry


def test_sentry_stays_off_without_a_dsn(monkeypatch):
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))

    configure_sentry(make_test_settings())
    configure_sentry(make_test_settings(SENTRY_DSN="   "))

    assert calls == []


def test_sentry_reports_errors_without_customer_data(api, monkeypatch):
    client, _owner, headers = api
    events = []
    # A function transport keeps every event in the process: nothing is sent anywhere.
    configure_sentry(
        make_test_settings(SENTRY_DSN="http://key@localhost:9/1"), transport=events.append
    )

    # Joined at run time, so the source lines Sentry attaches to a frame do not contain them.
    name, account_number = "".join(["Ngo", "zi"]), "".join(["01234", "56789"])

    def broken(*_args, **_kwargs):
        raise RuntimeError(f"{name} {account_number}")

    monkeypatch.setattr("paysplit.modules.wallets.service.list_wallets", broken)
    try:
        client.get(f"{WALLETS}?cursor=secret-" + "cursor", headers=headers)
        sentry_sdk.flush()
    finally:
        sentry_sdk.init()  # without a DSN this switches reporting off again

    assert events
    sent = json.dumps(events, default=str)
    assert "RuntimeError" in sent
    token = headers["Authorization"].split()[1]
    for secret in (name, account_number, "secret-" + "cursor", token):
        assert secret not in sent
