"""PostgreSQL integration coverage for split rule configuration."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from tests.conftest import make_test_settings
from tests.fakes import FakePaymentProvider
from tests.integration.test_wallets_beneficiaries import _auth_headers, _create_user

from paysplit.main import create_app
from paysplit.modules.audit import service as audit_service
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.rules import service as rules_service
from paysplit.modules.rules.models import WALLET_UNIQUE, SplitRule
from paysplit.worker import Job

RULES = "/api/v1/rules"
WALLETS = "/api/v1/wallets"
BENEFICIARIES = "/api/v1/beneficiaries"


@pytest.fixture
def api(pg_session_factory):
    settings = make_test_settings()
    app = create_app(settings)
    provider = FakePaymentProvider()
    app.state.payment_provider = provider
    owner = _create_user(pg_session_factory, email="rules-owner@example.com")
    headers = _auth_headers(owner, settings.JWT_SECRET)
    try:
        with TestClient(app) as client:
            yield client, owner, headers, provider
    finally:
        app.state.engine.dispose()


def _wallet_rule_payload(client, headers, *, priority=1):
    wallet = client.post(WALLETS, headers=headers, json={"name": "Rent", "category": "rent"})
    assert wallet.status_code == 201
    return {
        "name": "Rent allocation",
        "destination_type": "wallet",
        "wallet_id": wallet.json()["id"],
        "method": "fixed",
        "value": 50_000,
        "priority": priority,
    }


def _assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def test_lifecycle_audits_and_destination_summaries(api, pg_session_factory):
    client, owner, headers, provider = api
    payload = _wallet_rule_payload(client, headers)
    created = client.post(RULES, headers=headers, json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    rule_id = body["id"]
    url = f"{RULES}/{rule_id}"
    wallet_url = f"{WALLETS}/{payload['wallet_id']}"
    assert body["status"] == "draft"
    assert client.get(wallet_url, headers=headers).json()["existing_rule"] == {
        "id": rule_id,
        "status": "draft",
    }
    assert client.get(WALLETS, headers=headers).json()["items"][0]["existing_rule"] == {
        "id": rule_id,
        "status": "draft",
    }

    edited = client.patch(url, headers=headers, json={"method": "percentage", "value": 10_000})
    assert edited.status_code == 200
    assert client.get(url, headers=headers).json()["value"] == 10_000
    _assert_error(
        client.patch(url, headers=headers, json={"value": 10_001}), 422, "VALIDATION_ERROR"
    )
    needs_kyc = client.post(f"{url}/activate", headers=headers)
    _assert_error(needs_kyc, 403, "KYC_REQUIRED")
    assert needs_kyc.json()["error"]["details"]["action"] == "rule_activation"
    _assert_error(client.post(f"{url}/pause", headers=headers), 409, "INVALID_RULE_TRANSITION")

    with pg_session_factory.begin() as session:
        verification = KycVerification(
            user_id=owner.id,
            provider="didit",
            overall_status="approved",
            id_type="bvn",
            identifier_encrypted="fixture",
            identifier_last4="1234",
            tier="verified",
        )
        session.add(verification)
        session.flush()
        verification_id = verification.id

    for action, expected_status in (("activate", "active"), ("pause", "paused")):
        response = client.post(f"{url}/{action}", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == expected_status
        duplicate = client.post(RULES, headers=headers, json=payload)
        _assert_error(duplicate, 409, "RULE_ALREADY_EXISTS_FOR_DESTINATION")
        assert duplicate.json()["error"]["details"]["existing_rule_id"] == rule_id

    with pg_session_factory.begin() as session:
        session.get(KycVerification, verification_id).overall_status = "reverification_required"
    needs_kyc = client.post(f"{url}/resume", headers=headers)
    _assert_error(needs_kyc, 403, "KYC_REQUIRED")
    assert needs_kyc.json()["error"]["details"]["action"] == "rule_activation"
    with pg_session_factory.begin() as session:
        session.get(KycVerification, verification_id).overall_status = "approved"

    resumed = client.post(f"{url}/resume", headers=headers)
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "active"
    _assert_error(client.post(f"{url}/resume", headers=headers), 409, "INVALID_RULE_TRANSITION")
    deleted = client.delete(url, headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert deleted.json()["deleted_at"] is not None
    _assert_error(client.get(url, headers=headers), 404, "SPLIT_RULE_NOT_FOUND")
    assert client.get(RULES, headers=headers).json() == []
    assert client.get(wallet_url, headers=headers).json()["existing_rule"] is None
    replacement = client.post(RULES, headers=headers, json=payload)
    assert replacement.status_code == 201
    assert replacement.json()["id"] != rule_id
    assert provider.calls == []

    with pg_session_factory() as session:
        assert set(
            session.scalars(select(AuditLog.action).where(AuditLog.target_id == rule_id))
        ) == {
            "split_rule.created",
            "split_rule.updated",
            "split_rule.activated",
            "split_rule.paused",
            "split_rule.resumed",
            "split_rule.deleted",
        }
        assert session.scalar(select(Job.id)) is None


def test_concurrent_duplicates_and_database_constraint(api, pg_session_factory):
    client, owner, headers, _ = api
    payload = _wallet_rule_payload(client, headers)
    barrier = Barrier(2, timeout=10)

    def submit():
        barrier.wait()
        return client.post(RULES, headers=headers, json=payload)

    with ThreadPoolExecutor(max_workers=2) as executor:
        submissions = [executor.submit(submit) for _ in range(2)]
        created, duplicate = sorted(
            (submission.result(timeout=15) for submission in submissions),
            key=lambda response: response.status_code,
        )
    assert created.status_code == 201
    _assert_error(duplicate, 409, "RULE_ALREADY_EXISTS_FOR_DESTINATION")
    assert duplicate.json()["error"]["details"]["existing_rule_id"] == created.json()["id"]

    with pg_session_factory() as session:
        session.add(
            SplitRule(
                user_id=owner.id,
                name="Direct duplicate",
                destination_type="wallet",
                wallet_id=uuid.UUID(payload["wallet_id"]),
                method="fixed",
                value=1,
                priority=1,
            )
        )
        with pytest.raises(IntegrityError) as exc:
            session.flush()
        assert exc.value.orig.diag.constraint_name == WALLET_UNIQUE


def test_ownership_validation_and_priority_order(api, pg_session_factory):
    client, _, headers, provider = api
    settings = make_test_settings()
    outsider = _create_user(pg_session_factory, email="rules-outsider@example.com")
    outsider_headers = _auth_headers(outsider, settings.JWT_SECRET)
    unverified = _create_user(
        pg_session_factory,
        email="rules-unverified@example.com",
        email_verified=False,
    )
    unverified_headers = _auth_headers(unverified, settings.JWT_SECRET)
    payload = _wallet_rule_payload(client, headers, priority=2)
    created = client.post(RULES, headers=headers, json=payload)
    assert created.status_code == 201
    rule_id = created.json()["id"]
    rule_url = f"{RULES}/{rule_id}"

    _assert_error(
        client.post(RULES, headers=unverified_headers, json=payload), 403, "EMAIL_NOT_VERIFIED"
    )
    _assert_error(
        client.post(RULES, headers=outsider_headers, json=payload), 404, "WALLET_NOT_FOUND"
    )
    _assert_error(
        client.post(
            RULES,
            headers=headers,
            json={
                **payload,
                "wallet_id": str(uuid.uuid4()),
            },
        ),
        404,
        "WALLET_NOT_FOUND",
    )
    for method, path in (("GET", ""), ("PATCH", ""), ("DELETE", ""), ("POST", "/activate")):
        kwargs = {"json": {"name": "Foreign update"}} if method == "PATCH" else {}
        _assert_error(
            client.request(method, rule_url + path, headers=outsider_headers, **kwargs),
            404,
            "SPLIT_RULE_NOT_FOUND",
        )
    assert client.get(RULES, headers=outsider_headers).json() == []

    for fields in (
        {"priority": 0},
        {"priority": 11},
        {"value": True},
        {"value": 1.5},
        {"value": 0},
        {"value": "100"},
        {"method": "percentage", "value": 10_001},
        {"destination_type": "beneficiary"},
        {"beneficiary_id": str(uuid.uuid4())},
    ):
        _assert_error(
            client.post(RULES, headers=headers, json={**payload, **fields}), 422, "VALIDATION_ERROR"
        )

    beneficiary = client.post(
        BENEFICIARIES,
        headers=headers,
        json={
            "name": "Mum",
            "category": "family",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    )
    assert beneficiary.status_code == 201, beneficiary.text
    beneficiary_id = beneficiary.json()["id"]
    provider_calls = provider.calls.copy()
    beneficiary_payload = {
        "name": "Mum allocation",
        "destination_type": "beneficiary",
        "beneficiary_id": beneficiary_id,
        "method": "percentage",
        "value": 1,
        "priority": 1,
    }
    created_beneficiary_rule = client.post(RULES, headers=headers, json=beneficiary_payload)
    assert created_beneficiary_rule.status_code == 201
    beneficiary_rule_id = created_beneficiary_rule.json()["id"]
    assert provider.calls == provider_calls
    for path in (BENEFICIARIES, f"{BENEFICIARIES}/{beneficiary_id}"):
        result = client.get(path, headers=headers).json()
        row = result["items"][0] if path == BENEFICIARIES else result
        assert row["existing_rule"] == {"id": beneficiary_rule_id, "status": "draft"}

    duplicate = client.patch(
        rule_url,
        headers=headers,
        json={
            "destination_type": "beneficiary",
            "wallet_id": None,
            "beneficiary_id": beneficiary_id,
        },
    )
    _assert_error(duplicate, 409, "RULE_ALREADY_EXISTS_FOR_DESTINATION")
    assert duplicate.json()["error"]["details"]["existing_rule_id"] == beneficiary_rule_id

    payload_tie = _wallet_rule_payload(client, headers, priority=2)
    tie = client.post(RULES, headers=headers, json=payload_tie)
    assert tie.status_code == 201
    assert [row["id"] for row in client.get(RULES, headers=headers).json()] == [
        beneficiary_rule_id,
        rule_id,
        tie.json()["id"],
    ]
    assert (
        client.delete(f"{WALLETS}/{payload_tie['wallet_id']}", headers=headers).status_code == 200
    )
    _assert_error(
        client.patch(f"{RULES}/{tie.json()['id']}", headers=headers, json={"name": "Gone"}),
        404,
        "WALLET_NOT_FOUND",
    )


def test_opposing_moves_reject_occupied_destinations(api, monkeypatch):
    client, _, headers, _ = api
    first = _wallet_rule_payload(client, headers)
    second = _wallet_rule_payload(client, headers)
    created = [client.post(RULES, headers=headers, json=payload) for payload in (first, second)]
    assert [response.status_code for response in created] == [201, 201]
    first_id, second_id = (response.json()["id"] for response in created)

    barrier = Barrier(2, timeout=10)
    lock_destination = rules_service._lock_destination

    def synchronize_moves(*args):
        lock_destination(*args)
        barrier.wait()

    monkeypatch.setattr(rules_service, "_lock_destination", synchronize_moves)

    def move(rule_id, target_wallet_id):
        return client.patch(
            f"{RULES}/{rule_id}", headers=headers, json={"wallet_id": target_wallet_id}
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        to_second = executor.submit(move, first_id, second["wallet_id"])
        to_first = executor.submit(move, second_id, first["wallet_id"])
        for request, competing_id in ((to_second, second_id), (to_first, first_id)):
            response = request.result(timeout=15)
            _assert_error(response, 409, "RULE_ALREADY_EXISTS_FOR_DESTINATION")
            assert response.json()["error"]["details"]["existing_rule_id"] == competing_id


def test_audit_failure_rolls_back_rule_write(api, pg_session_factory, monkeypatch):
    client, _, headers, _ = api
    payload = _wallet_rule_payload(client, headers)

    def fail(*args, **kwargs):
        raise RuntimeError("Audit unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(audit_service, "record", fail)
        with pytest.raises(RuntimeError, match="Audit unavailable"):
            client.post(RULES, headers=headers, json=payload)

    with pg_session_factory() as session:
        assert session.scalar(select(SplitRule.id)) is None
        assert (
            session.scalar(select(AuditLog.id).where(AuditLog.target_type == "split_rule")) is None
        )
    assert client.post(RULES, headers=headers, json=payload).status_code == 201


def test_openapi_types(api):
    client, _, _, _ = api
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    assert paths[RULES]["post"]["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/SplitRuleCreateRequest",
    }
    assert paths[RULES]["get"]["responses"]["200"]["content"]["application/json"]["schema"][
        "items"
    ] == {"$ref": "#/components/schemas/SplitRuleResponse"}
    assert paths["/api/v1/me/expected-salary-day"]["put"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"] == {"$ref": "#/components/schemas/ExpectedSalaryDayResponse"}
    for path, method, codes in (
        (RULES, "get", (401,)),
        (RULES, "post", (401, 403, 404, 409, 422)),
        (f"{RULES}/{{rule_id}}", "get", (401, 404, 422)),
        (f"{RULES}/{{rule_id}}", "patch", (401, 403, 404, 409, 422)),
        (f"{RULES}/{{rule_id}}", "delete", (401, 403, 404, 422)),
        (f"{RULES}/{{rule_id}}/activate", "post", (401, 403, 404, 409, 422)),
        (f"{RULES}/{{rule_id}}/pause", "post", (401, 403, 404, 409, 422)),
        (f"{RULES}/{{rule_id}}/resume", "post", (401, 403, 404, 409, 422)),
        ("/api/v1/me/expected-salary-day", "put", (401, 403, 422)),
    ):
        for code in codes:
            response = paths[path][method]["responses"][str(code)]
            assert response["content"]["application/json"]["schema"] == {
                "$ref": "#/components/schemas/ErrorEnvelope",
            }
    assert set(schema["components"]["schemas"]["ErrorBody"]["required"]) == {
        "code",
        "message",
        "details",
        "request_id",
    }


def test_nul_name_is_rejected_on_create_and_patch(api):
    client, _, headers, _ = api
    payload = _wallet_rule_payload(client, headers)
    invalid_name = {"name": "Invalid\x00name"}
    rejected = client.post(RULES, headers=headers, json={**payload, **invalid_name})
    _assert_error(rejected, 422, "VALIDATION_ERROR")
    created = client.post(RULES, headers=headers, json=payload)
    assert created.status_code == 201
    rule_url = f"{RULES}/{created.json()['id']}"
    rejected = client.patch(rule_url, headers=headers, json=invalid_name)
    _assert_error(rejected, 422, "VALIDATION_ERROR")
    assert client.get(rule_url, headers=headers).json()["name"] == payload["name"]
