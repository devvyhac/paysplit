"""Admin inspection API: admin-only, PII masked, every read of user data audited."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _auth_headers, _create_user

from paysplit.adapters.payment.port import PayInWebhookEvent
from paysplit.common.security import mask_name
from paysplit.core.ledger_rules import AccountType
from paysplit.main import create_app
from paysplit.modules.audit import service as audit_service
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.service import execute_split
from paysplit.modules.wallets.models import Wallet
from paysplit.modules.webhooks.service import ingest_payment_event

BASE = "/api/v1/admin"
PATHS = ["/overview", "/users", "/users/{user_id}", "/salary-payments", "/audit-logs"]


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
    client, _admin, customer_headers, customer, _pending = api
    path = path.format(user_id=customer.id)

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


def _destinations_and_a_run(session_factory, user_id: uuid.UUID) -> None:
    """A salary account, a wallet and a beneficiary rule, and one split of 100,000 kobo."""
    with session_factory() as session:
        salary = ledger_service.create_user_ledger_account(
            session, user_id, AccountType.SALARY, currency="NGN"
        )
        pot = ledger_service.create_user_ledger_account(
            session, user_id, AccountType.WALLET, currency="NGN"
        )
        account = CollectionAccount(
            user_id=user_id,
            ledger_account_id=salary.id,
            provider="simulator",
            account_number="9000000042",
            account_name="Ada Okafor",
            bank_name="PaySplit Simulation",
            status="active",
        )
        wallet = Wallet(
            user_id=user_id, ledger_account_id=pot.id, name="Rainy day", category="savings"
        )
        beneficiary = Beneficiary(
            user_id=user_id,
            name="Chinedu Obi",
            category="family",
            bank_code="058",
            bank_name="Guaranty Trust Bank",
            account_number_encrypted="encrypted-0123456789",
            account_last4="6789",
            account_name="Chinedu Emeka Obi",
        )
        session.add_all([account, wallet, beneficiary])
        session.flush()
        for priority, kind, target in ((1, "wallet", wallet), (2, "beneficiary", beneficiary)):
            session.add(
                SplitRule(
                    user_id=user_id,
                    name=f"Rule {priority}",
                    destination_type=kind,
                    wallet_id=target.id if kind == "wallet" else None,
                    beneficiary_id=target.id if kind == "beneficiary" else None,
                    method="fixed",
                    # The second cannot be paid, so the run records a skip and its reason.
                    value=40_000 if priority == 1 else 90_000,
                    priority=priority,
                    status="active",
                )
            )
        session.commit()
        assert (
            ingest_payment_event(
                session,
                event=PayInWebhookEvent(
                    provider="simulator",
                    event_key="detail",
                    event_type="salary.pay_in",
                    provider_reference="detail",
                    account_number="9000000042",
                    amount_kobo=100_000,
                    currency="NGN",
                    paid_at=datetime.now(UTC),
                    is_confirmed_pay_in=True,
                ),
            )
            == "credited"
        )
        payment_id = session.scalar(select(SalaryPayment.id))
        execute_split(session, payment_id=payment_id, trigger="automatic")
        session.commit()


def test_user_detail_shows_destinations_rules_runs_and_eligibility(api, pg_session_factory):
    client, headers, _customer_headers, customer, pending = api
    _destinations_and_a_run(pg_session_factory, customer.id)

    response = client.get(f"{BASE}/users/{customer.id}", headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["pay_in_eligible"], body["pay_in_ineligible_reason"]) == (True, None)
    assert body["salary_account"]["account_number_masked"] == "******0042"
    assert body["salary_account"]["balance_kobo"] == 60_000
    [wallet] = body["wallets"]
    assert (wallet["name"], wallet["balance_kobo"]) == ("Rainy day", 40_000)
    [beneficiary] = body["beneficiaries"]
    assert beneficiary["name_masked"] == "C*** O***"
    assert beneficiary["account_name_masked"] == "C*** E*** O***"
    assert beneficiary["account_number_masked"] == "******6789"
    assert [(r["destination_name"], r["value"], r["status"]) for r in body["rules"]] == [
        ("Rainy day", "40000", "active"),
        ("C*** O***", "90000", "active"),
    ]
    assert body["salary_payments"]["total"] == 1
    assert body["salary_payments"]["items"][0]["split_status"] == "partially_completed"
    assert body["split_executions"]["total"] == 1
    [run] = body["split_executions"]["items"]
    assert [(i["destination_name"], i["status"], i["reason"]) for i in run["items"]] == [
        ("Rainy day", "success", None),
        ("C*** O***", "skipped", "insufficient_funds"),
    ]
    for secret in (
        "customer@example.com",
        "+2348012345678",
        "12345678901",
        "9000000042",
        "Chinedu",
        "encrypted-",
        customer.last_name,
    ):
        assert secret not in response.text
    with pg_session_factory() as session:
        entry = session.scalar(select(AuditLog).where(AuditLog.action == "admin.user_viewed"))
        assert (entry.target_type, entry.target_id) == ("user", str(customer.id))

    paged = client.get(f"{BASE}/users/{customer.id}?runs_offset=1", headers=headers).json()
    assert paged["split_executions"]["items"] == []
    unready = client.get(f"{BASE}/users/{pending.id}", headers=headers).json()
    assert unready["pay_in_ineligible_reason"] == "kyc_not_approved"
    assert unready["salary_account"] is None and unready["wallets"] == []
    missing = client.get(f"{BASE}/users/{uuid.uuid4()}", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "USER_NOT_FOUND"


def test_user_search_by_name_or_email_is_not_written_to_the_audit_log(api, pg_session_factory):
    client, headers, _customer_headers, customer, _pending = api

    def found(term: str) -> list[str]:
        response = client.get(f"{BASE}/users", headers=headers, params={"q": term})
        assert response.status_code == 200, response.text
        assert "customer@example.com" not in response.text
        return [item["id"] for item in response.json()["items"]]

    assert found("CUSTOMER@exam") == [str(customer.id)]
    assert str(customer.id) in found(f"{customer.first_name} {customer.last_name}".lower())
    assert found("nobody") == []
    # Wildcards are matched literally.
    assert found("%") == [] and found("c_stomer") == []
    assert client.get(f"{BASE}/users?q=%00", headers=headers).status_code == 422
    with pg_session_factory() as session:
        entries = list(session.scalars(select(AuditLog)))
        assert all(entry.metadata_json["searched"] for entry in entries)
        assert "CUSTOMER" not in json.dumps([entry.metadata_json for entry in entries])


@pytest.mark.parametrize("path", ["/users", "/salary-payments", "/audit-logs"])
def test_date_filters_include_both_days(api, pg_session_factory, path):
    client, headers, _customer_headers, customer, _pending = api
    _pay_in(pg_session_factory, customer.id, "ref-today", "provider_verified")
    with pg_session_factory() as session:
        audit_service.record(session, action="test.event")
        session.commit()
    today = datetime.now(UTC).date()

    def count(**params) -> int:
        response = client.get(BASE + path, headers=headers, params=params)
        assert response.status_code == 200, response.text
        return len(response.json()["items"])

    assert count(**{"from": today, "to": today}) > 0
    assert count(**{"to": today - timedelta(days=1)}) == 0
    assert count(**{"from": today + timedelta(days=1)}) == 0
    assert count(to="9999-12-31") > 0
    assert client.get(f"{BASE}{path}?from=nonsense", headers=headers).status_code == 422
