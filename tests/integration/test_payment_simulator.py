"""Real PostgreSQL coverage for simulated accounts, admin requests and outbox delivery."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Lock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select, update
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _auth_headers, _create_user, _StubEmailProvider

from paysplit.adapters.payment import simulator
from paysplit.common.security import mask_identifier
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry
from paysplit.modules.salary import simulator_service
from paysplit.modules.salary.models import SalaryPayment, SimulatedPayIn
from paysplit.modules.splits.models import SplitExecution
from paysplit.modules.webhooks.models import ProviderEvent
from paysplit.worker import (
    JOB_TYPE_EXECUTE_SPLIT,
    JOB_TYPE_SEND_EMAIL,
    JOB_TYPE_SIMULATED_PAY_IN,
    Job,
    enqueue_job,
    run_once,
)

BASE = "/api/v1/admin/simulated-pay-ins"
ACCOUNT = "/api/v1/salary-account"


@pytest.fixture
def scenario(pg_session_factory):
    settings = make_test_settings(PAYMENT_PROVIDER="simulator")
    app = create_app(settings)
    app.state.session_factory = pg_session_factory
    admin = _create_user(pg_session_factory, email="admin@example.test", kyc_approved=False)
    with pg_session_factory() as session:
        session.execute(update(User).where(User.id == admin.id).values(role="admin"))
        session.commit()
    admin.role = "admin"
    first = _create_user(pg_session_factory, email="first@example.test")
    second = _create_user(pg_session_factory, email="second@example.test")
    with TestClient(app) as client:
        yield client, settings, admin, first, second


def _balances(session_factory):
    with session_factory() as session:
        return dict(
            session.execute(
                select(LedgerAccount.user_id, LedgerAccount.cached_balance).where(
                    LedgerAccount.account_type == "salary"
                )
            ).all()
        )


def _make_due(session_factory, reference):
    earlier = datetime.now(UTC) - timedelta(seconds=1)
    with session_factory() as session:
        session.execute(update(Job).where(Job.idempotency_key == reference).values(run_at=earlier))
        session.execute(
            update(SimulatedPayIn)
            .where(SimulatedPayIn.reference == reference)
            .values(scheduled_at=earlier)
        )
        session.commit()


def test_simulator_configuration_isolated_and_production_disallowed(monkeypatch):
    assert make_test_settings(PAYMENT_PROVIDER="auto").payment_simulator_enabled
    assert not make_test_settings(
        APP_ENV="production", PAYMENT_PROVIDER="paystack", PAYOUT_FUNDING_MODE="verified_funds"
    ).payment_simulator_enabled
    with pytest.raises(ValidationError, match="simulator is unavailable in production"):
        make_test_settings(APP_ENV="production", PAYMENT_PROVIDER="simulator")

    def unexpected_upstream(*args, **kwargs):
        pytest.fail("The payment simulator contacted an upstream service")

    monkeypatch.setattr(httpx.Client, "send", unexpected_upstream)
    adapter = simulator.SimulatedPaymentAdapter()
    assert adapter.list_banks() == adapter.list_banks()
    assert adapter.resolve_account(account_number="0123456789", bank_code="044").account_name == (
        "Simulated Account 6789"
    )


def test_concurrent_provision_retries_collision_and_skips_identity_decryption(
    scenario, pg_session_factory, monkeypatch
):
    client, settings, _, first, second = scenario
    forbidden = _create_user(
        pg_session_factory, email="unapproved@example.test", kyc_approved=False
    )
    assert (
        client.post(ACCOUNT, headers=_auth_headers(forbidden, settings.JWT_SECRET)).status_code
        == 403
    )
    assert client.post(ACCOUNT).status_code == 401

    requests = iter([12, 12, 13])
    lock = Lock()

    def next_number(_bound):
        with lock:
            return next(requests)

    def unexpected_decryption(*args):
        pytest.fail("Simulated provisioning decrypted a KYC identifier")

    monkeypatch.setattr(simulator.secrets, "randbelow", next_number)
    monkeypatch.setattr("paysplit.common.security.decrypt_pii", unexpected_decryption)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(
                lambda user: client.post(ACCOUNT, headers=_auth_headers(user, settings.JWT_SECRET)),
                [first, first, second, second],
            )
        )
    assert sorted(response.status_code for response in responses) == [200, 200, 201, 201]
    numbers = [response.json()["account_number"] for response in responses]
    assert numbers[0] == numbers[1]
    assert numbers[2] == numbers[3]
    assert set(numbers) == {"9000000012", "9000000013"}
    assert {response.json()["provider"] for response in responses} == {"simulator"}
    assert _balances(pg_session_factory) == {first.id: 0, second.id: 0}


def test_admin_delay_survives_interruption_and_concurrent_replay(
    scenario, pg_session_factory, monkeypatch
):
    client, settings, admin, first, second = scenario
    first_headers = _auth_headers(first, settings.JWT_SECRET)
    second_headers = _auth_headers(second, settings.JWT_SECRET)
    admin_headers = _auth_headers(admin, settings.JWT_SECRET) | {"Idempotency-Key": "demo"}
    first_number = client.post(ACCOUNT, headers=first_headers).json()["account_number"]
    second_number = client.post(ACCOUNT, headers=second_headers).json()["account_number"]
    assert first_number != second_number

    wallet = client.post(
        "/api/v1/wallets",
        headers=first_headers,
        json={
            "name": "Savings",
            "category": "savings",
        },
    )
    assert wallet.status_code == 201
    rule = client.post(
        "/api/v1/rules",
        headers=first_headers,
        json={
            "name": "Savings allocation",
            "wallet_id": wallet.json()["id"],
            "destination_type": "wallet",
            "method": "fixed",
            "value": 100,
            "priority": 1,
        },
    )
    assert rule.status_code == 201
    assert (
        client.post(
            f"/api/v1/rules/{rule.json()['id']}/activate",
            headers=first_headers,
        ).status_code
        == 200
    )

    assert client.get(f"{BASE}/customers").status_code == 401
    assert client.get(f"{BASE}/customers", headers=first_headers).status_code == 403
    customers = client.get(f"{BASE}/customers", headers=admin_headers).json()
    assert {row["id"] for row in customers} == {str(first.id), str(second.id)}
    review = client.get(f"{BASE}/customers/{first.id}", headers=admin_headers).json()
    assert review["account_number_masked"] == mask_identifier(first_number)
    assert [(row["name"], row["destination_name"], row["value"]) for row in review["rules"]] == [
        ("Savings allocation", "Savings", "100"),
    ]

    body = {"customer_id": str(first.id), "amount_kobo": 300_000, "delay_seconds": 120}
    for invalid in (0, -1, 3.5, "5", True):
        assert (
            client.post(
                BASE, headers=admin_headers, json={**body, "amount_kobo": invalid}
            ).status_code
            == 422
        )
    assert (
        client.post(BASE, headers=admin_headers, json={**body, "delay_seconds": 3601}).status_code
        == 422
    )
    assert (
        client.post(BASE, headers=_auth_headers(admin, settings.JWT_SECRET), json=body).status_code
        == 422
    )

    with ThreadPoolExecutor(max_workers=4) as pool:
        registrations = list(
            pool.map(lambda _: client.post(BASE, headers=admin_headers, json=body), range(4))
        )
    assert sorted(response.status_code for response in registrations) == [200, 200, 200, 202]
    references = {response.json()["reference"] for response in registrations}
    assert len(references) == 1
    reference = references.pop()
    assert [response.json()["duplicate"] for response in registrations].count(False) == 1
    assert (
        client.post(
            BASE, headers=admin_headers, json={**body, "customer_id": str(second.id)}
        ).status_code
        == 409
    )
    assert client.get(f"{BASE}/missing", headers=admin_headers).status_code == 404
    assert client.post(f"{BASE}/missing/replay", headers=admin_headers).status_code == 404
    assert (
        client.post(f"{BASE}/{reference}/replay", headers=admin_headers).json()["status"]
        == "scheduled"
    )
    assert run_once(pg_session_factory, _StubEmailProvider(), simulator_enabled=True) == 0
    assert _balances(pg_session_factory) == {first.id: 0, second.id: 0}

    _make_due(pg_session_factory, reference)
    original = simulator_service.deliver_pay_in

    class WorkerInterrupted(BaseException):
        pass

    def interrupted(session, request, *, provider):
        assert original(session, request, provider=provider) == "credited"
        raise WorkerInterrupted

    with monkeypatch.context() as patch:
        patch.setattr(simulator_service, "deliver_pay_in", interrupted)
        with pytest.raises(WorkerInterrupted):
            run_once(pg_session_factory, _StubEmailProvider(), simulator_enabled=True)

    assert _balances(pg_session_factory) == {first.id: 0, second.id: 0}
    with pg_session_factory() as session:
        assert session.get(SimulatedPayIn, reference).status == "scheduled"
        assert session.scalar(select(Job).where(Job.idempotency_key == reference)).attempts == 0
        assert session.scalar(select(func.count()).select_from(ProviderEvent)) == 0

    with ThreadPoolExecutor(max_workers=4) as pool:
        processed = list(
            pool.map(
                lambda _: run_once(
                    pg_session_factory, _StubEmailProvider(), simulator_enabled=True
                ),
                range(4),
            )
        )
    # Confirmed pay-in delivery, its salary email and its split job each occupy a
    # worker batch slot. The split job allocates the configured wallet rule.
    assert sum(processed) == 3
    status = client.get(f"{BASE}/{reference}", headers=admin_headers).json()
    assert status["status"] == "credited"
    assert status["split_status"] == "successful"
    assert status["account_number_masked"] == mask_identifier(first_number)
    with ThreadPoolExecutor(max_workers=4) as pool:
        replays = list(
            pool.map(
                lambda _: client.post(f"{BASE}/{reference}/replay", headers=admin_headers), range(4)
            )
        )
    assert all(response.status_code == 200 and response.json()["duplicate"] for response in replays)
    assert _balances(pg_session_factory) == {first.id: 299_900, second.id: 0}
    with pg_session_factory() as session:
        wallet_balance = session.scalar(
            select(LedgerAccount.cached_balance).where(
                LedgerAccount.user_id == first.id,
                LedgerAccount.account_type == "wallet",
            )
        )
        assert wallet_balance == 100
        execution = session.scalars(select(SplitExecution)).one()
        assert (execution.trigger, execution.status) == ("automatic", "successful")
        event = session.scalars(select(ProviderEvent)).one()
        assert event.provider == "simulator"
        assert event.event_key == reference
        payment = session.scalars(select(SalaryPayment)).one()
        assert payment.user_id == first.id
        entries = session.scalars(
            select(LedgerEntry).where(LedgerEntry.transaction_id == payment.ledger_transaction_id)
        ).all()
        assert sorted(entry.signed_amount for entry in entries) == [-300_000, 300_000]
        assert session.scalars(select(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT)).one()
        delivery = session.scalars(
            select(Job).where(Job.job_type == JOB_TYPE_SIMULATED_PAY_IN)
        ).one()
        assert (delivery.status, delivery.attempts) == ("completed", 1)
        audit = session.scalars(
            select(AuditLog).where(AuditLog.action == "simulator.pay_in_registered")
        ).one()
        assert audit.actor_user_id == admin.id


def test_immediate_recheck_and_gateway_isolation(scenario, pg_session_factory, monkeypatch):
    client, settings, admin, first, second = scenario
    admin_headers = _auth_headers(admin, settings.JWT_SECRET)
    first_headers = _auth_headers(first, settings.JWT_SECRET)
    second_headers = _auth_headers(second, settings.JWT_SECRET)
    first_account = client.post(ACCOUNT, headers=first_headers).json()
    second_account = client.post(ACCOUNT, headers=second_headers).json()
    assert second_account["provider"] == "simulator"

    def unexpected_upstream(*args, **kwargs):
        pytest.fail("The payment simulator contacted Paystack")

    monkeypatch.setattr("paysplit.adapters.payment.paystack.httpx.Client", unexpected_upstream)
    with pg_session_factory() as session:
        session.execute(
            update(CollectionAccount)
            .where(CollectionAccount.user_id == second.id)
            .values(provider="paystack")
        )
        session.commit()

    assert client.get(ACCOUNT, headers=second_headers).json()["provider"] == "paystack"
    assert (
        client.post(ACCOUNT, headers=second_headers).json()["account_number"]
        == (second_account["account_number"])
    )
    signature = settings.PAYSTACK_WEBHOOK_SECRET
    assert (
        client.post(
            "/api/v1/webhooks/payments",
            headers={"x-paystack-signature": signature or "unsigned"},
            json={"account_number": first_account["account_number"]},
        ).status_code
        == 401
    )
    body = {"customer_id": str(first.id), "amount_kobo": 2500}
    assert (
        client.post(
            BASE,
            headers=admin_headers | {"Idempotency-Key": "live"},
            json={**body, "customer_id": str(second.id)},
        ).status_code
        == 404
    )
    immediate = client.post(BASE, headers=admin_headers | {"Idempotency-Key": "now"}, json=body)
    assert immediate.status_code == 201
    assert immediate.json()["status"] == "credited"
    scheduled = client.post(
        BASE,
        headers=admin_headers | {"Idempotency-Key": "later"},
        json={**body, "delay_seconds": 120},
    )
    assert scheduled.status_code == 202
    reference = scheduled.json()["reference"]
    _make_due(pg_session_factory, reference)
    with pg_session_factory() as session:
        session.execute(
            update(KycVerification)
            .where(KycVerification.user_id == first.id)
            .values(overall_status="reverification_required")
        )
        session.commit()
    # Drain the immediate credit's split job and salary email, and process the due
    # simulator request that fails its fresh eligibility check.
    assert run_once(pg_session_factory, _StubEmailProvider(), simulator_enabled=True) == 3
    failed = client.get(f"{BASE}/{reference}", headers=admin_headers).json()
    assert (failed["status"], failed["failure_code"]) == (
        "failed",
        "SIMULATOR_CUSTOMER_INELIGIBLE",
    )
    assert _balances(pg_session_factory) == {first.id: 2500, second.id: 0}
    with pg_session_factory() as session:
        assert session.scalar(select(func.count()).select_from(ProviderEvent)) == 1

    monkeypatch.undo()
    disabled_app = create_app(make_test_settings(PAYMENT_PROVIDER="paystack"))
    with TestClient(disabled_app) as disabled:
        assert disabled.get(f"{BASE}/customers", headers=admin_headers).status_code == 404


def test_orphaned_simulator_job_does_not_block_other_jobs(pg_session_factory):
    with pg_session_factory() as session:
        orphan = enqueue_job(
            session, job_type=JOB_TYPE_SIMULATED_PAY_IN, payload={"reference": "missing"}
        )
        email = enqueue_job(
            session,
            job_type=JOB_TYPE_SEND_EMAIL,
            payload={"to": "customer@example.com", "subject": "PaySplit", "html": "", "text": ""},
        )
        session.commit()
        orphan_id, email_id = orphan.id, email.id

    assert run_once(pg_session_factory, _StubEmailProvider(), simulator_enabled=True) == 2
    with pg_session_factory() as session:
        orphan = session.get(Job, orphan_id)
        assert orphan.status == "dead_letter"
        assert orphan.attempts == 1
        assert orphan.last_error == "Simulated pay-in request not found"
        assert session.get(Job, email_id).status == "completed"


def test_admin_lists_runs_and_inspects_rule_outcomes(scenario, pg_session_factory):
    client, settings, admin, first, second = scenario
    admin_headers = _auth_headers(admin, settings.JWT_SECRET)
    first_headers = _auth_headers(first, settings.JWT_SECRET)
    assert client.post(ACCOUNT, headers=first_headers).status_code in (200, 201)
    submitted = client.post(
        BASE,
        headers={**admin_headers, "Idempotency-Key": "inspect-run"},
        json={"customer_id": str(first.id), "amount_kobo": 50_000},
    )
    assert submitted.status_code == 201, submitted.text
    reference = submitted.json()["reference"]
    run_once(pg_session_factory, _StubEmailProvider())

    listing = client.get(BASE, headers=admin_headers, params={"customer_id": str(first.id)})
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["reference"] == reference
    assert client.get(BASE, headers=admin_headers, params={"status": "failed"}).json()["total"] == 0

    detail = client.get(f"{BASE}/{reference}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["salary_payment_id"] is not None
    assert detail.json()["amount_kobo"] == 50_000

    assert client.get(f"{BASE}/customers", headers=admin_headers).status_code == 200
    customer = client.get(f"{BASE}/customers/{first.id}", headers=admin_headers)
    assert customer.status_code == 200, customer.text

    assert client.get(BASE, headers=first_headers).status_code == 403
    with pg_session_factory() as session:
        reads = list(
            session.scalars(
                select(AuditLog.action).where(
                    AuditLog.actor_user_id == admin.id, AuditLog.action.like("admin.%")
                )
            )
        )
    assert sorted(reads) == [
        "admin.pay_in_viewed",
        "admin.pay_ins_listed",
        "admin.pay_ins_listed",
        "admin.simulator_customer_viewed",
        "admin.simulator_customers_listed",
    ]


def test_no_admin_response_carries_a_full_name_email_or_account_number(
    scenario, pg_session_factory
):
    client, settings, admin, first, _second = scenario
    admin_headers = _auth_headers(admin, settings.JWT_SECRET)
    first_headers = _auth_headers(first, settings.JWT_SECRET)
    with pg_session_factory() as session:
        session.execute(
            update(User).where(User.id == first.id).values(first_name="Chiamaka", last_name="Eze")
        )
        session.commit()
    account = client.post(ACCOUNT, headers=first_headers).json()
    beneficiary = client.post(
        "/api/v1/beneficiaries",
        headers=first_headers,
        json={
            "name": "Ngozi Adeyemi",
            "category": "family",
            "bank_code": "044",
            "bank_name": "Access Bank",
            "account_number": "0123456789",
        },
    )
    assert beneficiary.status_code == 201, beneficiary.text
    rule = client.post(
        "/api/v1/rules",
        headers=first_headers,
        json={
            "name": "Family support",
            "beneficiary_id": beneficiary.json()["id"],
            "destination_type": "beneficiary",
            "method": "fixed",
            "value": 100,
            "priority": 1,
        },
    )
    assert rule.status_code == 201, rule.text
    activated = client.post(f"/api/v1/rules/{rule.json()['id']}/activate", headers=first_headers)
    assert activated.status_code == 200, activated.text

    submitted = client.post(
        BASE,
        headers=admin_headers | {"Idempotency-Key": "leak"},
        json={"customer_id": str(first.id), "amount_kobo": 50_000},
    )
    reference = submitted.json()["reference"]
    run_once(pg_session_factory, _StubEmailProvider(), simulator_enabled=True)

    detail = client.get(f"{BASE}/{reference}", headers=admin_headers)
    review = client.get(f"{BASE}/customers/{first.id}", headers=admin_headers)
    assert detail.json()["split"]["items"][0]["destination_name"] == "N*** A***"
    assert review.json()["rules"][0]["destination_name"] == "N*** A***"
    assert (review.json()["first_name"], review.json()["email_masked"]) == (
        "C***",
        "f***@example.test",
    )

    inspection = "/api/v1/admin"
    responses = [
        submitted,
        detail,
        review,
        client.get(f"{BASE}/customers", headers=admin_headers),
        client.get(BASE, headers=admin_headers),
        client.post(f"{BASE}/{reference}/replay", headers=admin_headers),
        *(
            client.get(f"{inspection}/{path}", headers=admin_headers)
            for path in ("overview", "users", "salary-payments", "audit-logs?limit=100")
        ),
    ]
    secrets = (
        "Chiamaka",
        "Eze",
        "Ada",
        "Okafor",
        "Ngozi",
        "Adeyemi",
        "first@example.test",
        "second@example.test",
        "admin@example.test",
        account["account_number"],
        account["account_name"],
        "0123456789",
    )
    for response in responses:
        assert response.status_code in (200, 201), response.text
        for secret in secrets:
            # Whole words only, so a short name cannot match inside a hex ID.
            assert not re.search(rf"\b{re.escape(secret)}\b", response.text), (
                response.request.url,
                secret,
            )
