"""Admin inspection API: admin-only, PII masked, every read of user data audited."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _auth_headers, _create_user

from paysplit.common.security import mask_name
from paysplit.main import create_app
from paysplit.modules.audit import service as audit_service
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.salary.models import SalaryPayment

BASE = "/api/v1/admin"
PATHS = ["/overview", "/users", "/salary-payments", "/audit-logs"]


@pytest.fixture()
def api(pg_session_factory):
    settings = make_test_settings()
    app = create_app(settings)
    app.state.session_factory = pg_session_factory
    customer = _create_user(pg_session_factory, email="customer@example.com")
    pending = _create_user(pg_session_factory, email="nokyc@example.com", kyc_approved=False)
    admin = _create_user(pg_session_factory, email="boss@example.com", kyc_approved=False)
    with pg_session_factory() as session:
        session.get(User, admin.id).role = "admin"
        session.commit()
    admin.role = "admin"
    with TestClient(app) as client:
        yield (
            client,
            _auth_headers(admin, settings.JWT_SECRET),
            _auth_headers(customer, settings.JWT_SECRET),
            customer,
            pending,
        )
    app.state.engine.dispose()


def _audit_actions(session_factory) -> list[str]:
    with session_factory() as session:
        return list(session.scalars(select(AuditLog.action)))


def _pay_in(session_factory, user_id: uuid.UUID | None, reference: str, provenance: str) -> None:
    with session_factory() as session:
        session.add(
            SalaryPayment(
                user_id=user_id,
                provider="paystack",
                provider_reference=reference,
                account_number="9912345678",
                amount_kobo=500_000,
                status="credited" if user_id else "unmatched",
                funding_provenance=provenance,
                paid_at=datetime.now(UTC),
                raw_metadata={"sender": "secret-sender"},
            )
        )
        session.commit()


@pytest.mark.parametrize("path", PATHS)
def test_only_admins_may_read(api, pg_session_factory, path):
    client, _admin, customer_headers, _customer, _pending = api

    assert client.get(BASE + path).status_code == 401
    denied = client.get(BASE + path, headers=customer_headers)

    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "ADMIN_REQUIRED"
    assert _audit_actions(pg_session_factory) == []


def test_users_show_kyc_state_with_pii_masked_and_are_audited(api, pg_session_factory):
    client, headers, _customer_headers, customer, pending = api

    response = client.get(f"{BASE}/users", headers=headers)

    assert response.status_code == 200, response.text
    items = {item["id"]: item for item in response.json()["items"]}
    row = items[str(customer.id)]
    assert row["kyc_status"] == "approved"
    assert row["email_masked"] == "c***@example.com"
    assert (row["first_name"], row["last_name"]) == (
        mask_name(customer.first_name),
        mask_name(customer.last_name),
    )
    assert row["identifier_masked"] == "*******8901"
    assert row["phone_masked"].endswith("5678") and row["phone_masked"].startswith("*")
    assert items[str(pending.id)]["kyc_status"] == "not_started"
    for secret in ("customer@example.com", "+2348012345678", "12345678901", "password"):
        assert secret not in response.text
    with pg_session_factory() as session:
        entry = session.scalar(select(AuditLog))
        assert entry.action == "admin.users_listed"
        assert entry.actor_role == "admin"
        assert str(customer.id) in entry.metadata_json["user_ids"]

    approved = client.get(f"{BASE}/users?kyc_status=approved", headers=headers).json()
    assert [item["id"] for item in approved["items"]] == [str(customer.id)]
    untouched = client.get(f"{BASE}/users?kyc_status=not_started", headers=headers).json()
    assert str(customer.id) not in {item["id"] for item in untouched["items"]}
    assert len(untouched["items"]) == 2


def test_audit_log_masks_names_and_account_numbers_written_unscrubbed(api, pg_session_factory):
    client, headers, *_ = api
    with pg_session_factory() as session:
        session.add(
            AuditLog(
                action="test.legacy",
                target_id="9912345678",
                metadata_json={
                    "full_name": "Ngozi Adeyemi",
                    "bank_name": "Example Bank",
                    "rows": [{"account_name": "Ngozi Adeyemi", "note": "paid 9912345678"}],
                    "account_number": "9912345678",
                    "email": "ngozi@example.com",
                },
            )
        )
        session.commit()

    response = client.get(f"{BASE}/audit-logs?action=test.legacy", headers=headers)

    assert response.status_code == 200, response.text
    for secret in ("Ngozi", "Adeyemi", "9912345678", "ngozi@example.com"):
        assert secret not in response.text
    metadata = response.json()["items"][0]["metadata"]
    assert metadata["full_name"] == "N*** A***"
    assert metadata["bank_name"] == "Example Bank"


def test_cursor_pages_cover_every_user_once(api):
    client, headers, *_ = api
    seen, cursor = [], None
    for _ in range(5):
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        body = client.get(f"{BASE}/users", headers=headers, params=params).json()
        seen += [item["id"] for item in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert len(seen) == len(set(seen)) == 3
    assert client.get(f"{BASE}/users?limit=101", headers=headers).status_code == 422
    assert client.get(f"{BASE}/users?cursor=bad", headers=headers).status_code == 400


def test_salary_payments_and_overview(api, pg_session_factory):
    client, headers, _customer_headers, customer, _pending = api
    _pay_in(pg_session_factory, customer.id, "ref-real", "provider_verified")
    _pay_in(pg_session_factory, None, "ref-unmatched", "simulated")

    listed = client.get(f"{BASE}/salary-payments", headers=headers)

    assert listed.status_code == 200, listed.text
    newest, oldest = listed.json()["items"]
    assert (newest["provider_reference"], newest["email_masked"]) == ("ref-unmatched", None)
    assert oldest["email_masked"] == "c***@example.com"
    assert oldest["account_number_masked"] == "******5678"
    assert oldest["split_status"] is None
    for secret in ("9912345678", "secret-sender", "customer@example.com"):
        assert secret not in listed.text
    mine = client.get(f"{BASE}/salary-payments?user_id={customer.id}", headers=headers).json()
    assert [item["provider_reference"] for item in mine["items"]] == ["ref-real"]

    overview = client.get(f"{BASE}/overview", headers=headers).json()
    assert overview["customers"] == 2
    assert overview["customers_by_kyc_status"] == {"approved": 1, "not_started": 1}
    assert [
        (row["funding_provenance"], row["status"], row["count"], row["amount_kobo"])
        for row in overview["salary_payments"]
    ] == [
        ("provider_verified", "credited", 1, 500_000),
        ("simulated", "unmatched", 1, 500_000),
    ]
    assert _audit_actions(pg_session_factory).count("admin.salary_payments_listed") == 2
    assert "admin.overview_viewed" in _audit_actions(pg_session_factory)


def test_audit_log_is_masked_stable_under_paging_and_audited(api, pg_session_factory):
    client, headers, *_ = api
    for number in range(3):
        with pg_session_factory() as session:
            audit_service.record(
                session,
                action="test.event",
                target_id=str(number),
                ip_address="203.0.113.77",
                metadata={"note": "mail ada@example.com"},
            )
            session.commit()

    first = client.get(f"{BASE}/audit-logs?limit=2", headers=headers)
    assert first.status_code == 200, first.text
    # Reading the log adds a row; the next page must not repeat or skip one.
    second = client.get(
        f"{BASE}/audit-logs",
        headers=headers,
        params={"limit": 2, "cursor": first.json()["next_cursor"]},
    ).json()
    items = first.json()["items"] + second["items"]

    assert [item["target_id"] for item in items] == ["2", "1", "0"]
    assert items[0]["ip_address_masked"] == "203.0.113.0/24"
    body = json.dumps(items)
    assert "203.0.113.77" not in body and "ada@example.com" not in body
    assert _audit_actions(pg_session_factory).count("admin.audit_logs_listed") == 2
    filtered = client.get(f"{BASE}/audit-logs?action=test.event", headers=headers).json()
    assert len(filtered["items"]) == 3
