"""A salary account is opened on KYC approval, and an abandoned attempt can be retried safely."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select, update
from tests.conftest import make_test_settings
from tests.fakes import FakePaymentProvider
from tests.integration.test_money_event_emails import _Outbox
from tests.integration.test_result_notifications import (  # noqa: F401
    SELFIE,
    _onboard,
    _start,
    _webhook,
    kyc_api,
)
from tests.integration.test_salary_collection import _auth_headers, _create_user

from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.common.errors import ConflictError
from paysplit.core.ledger_rules import AccountType
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts import service
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger import service as ledger_service
from paysplit.worker import JOB_TYPE_PROVISION_ACCOUNT, Job, run_once


def _jobs(factory) -> list[Job]:
    with factory() as session:
        return list(session.scalars(select(Job).where(Job.job_type == JOB_TYPE_PROVISION_ACCOUNT)))


def _accounts(factory) -> list[CollectionAccount]:
    with factory() as session:
        return list(session.scalars(select(CollectionAccount)))


def _work(factory, provider) -> None:
    run_once(factory, _Outbox(), account_provider=provider)


def _make_due(factory) -> None:
    with factory() as session:
        session.execute(
            update(Job)
            .where(Job.job_type == JOB_TYPE_PROVISION_ACCOUNT)
            .values(run_at=datetime.now(UTC))
        )
        session.commit()


def _age_accounts(factory) -> None:
    old = datetime.now(UTC) - service.PENDING_STALE_AFTER - timedelta(seconds=1)
    with factory() as session:
        session.execute(update(CollectionAccount).values(updated_at=old))
        session.commit()


def _abandoned_account(factory, user: User) -> None:
    """What a process that died between the two transactions leaves behind."""
    with factory() as session:
        ledger = ledger_service.create_user_ledger_account(
            session, user.id, AccountType.SALARY, currency="NGN"
        )
        session.add(
            CollectionAccount(
                user_id=user.id,
                ledger_account_id=ledger.id,
                provider="paystack",
                status="pending",
            )
        )
        session.commit()


def _queue_job(factory, user: User) -> None:
    with factory() as session:
        session.add(Job(job_type=JOB_TYPE_PROVISION_ACCOUNT, payload={"user_id": str(user.id)}))
        session.commit()


def test_synchronous_approval_opens_the_account(kyc_api, pg_session_factory):  # noqa: F811
    client, _app, _settings = kyc_api
    user, headers = _onboard(kyc_api, pg_session_factory, "auto@example.test")
    assert _start(client, headers, id_type="bvn", selfie_image=SELFIE)["overall_status"] == (
        "approved"
    )

    # A worker with no account adapter leaves the job for one that has it.
    run_once(pg_session_factory, _Outbox())
    assert [job.status for job in _jobs(pg_session_factory)] == ["pending"]
    assert _accounts(pg_session_factory) == []

    provider = FakePaymentProvider()
    _work(pg_session_factory, provider)

    assert [job.status for job in _jobs(pg_session_factory)] == ["completed"]
    [account] = _accounts(pg_session_factory)
    assert (account.user_id, account.status) == (user.id, "active")
    assert client.post("/api/v1/salary-account", headers=headers).status_code in {200, 201}
    assert len(_accounts(pg_session_factory)) == 1
    assert provider.calls == ["create_virtual_account"]


def test_callback_approval_queues_one_job(kyc_api, pg_session_factory):  # noqa: F811
    client, _app, settings = kyc_api
    user, headers = _onboard(kyc_api, pg_session_factory, "auto-hook@example.test", match="partial")
    _start(client, headers, id_type="nin", selfie_image=SELFIE)
    assert _jobs(pg_session_factory) == []

    payload = {"status": "Approved", "vendor_data": str(user.id)}
    _webhook(client, settings, payload)
    _webhook(client, settings, payload)

    assert [job.payload for job in _jobs(pg_session_factory)] == [{"user_id": str(user.id)}]
    _work(pg_session_factory, SimulatedPaymentAdapter())
    assert [a.status for a in _accounts(pg_session_factory)] == ["active"]


def test_rejection_queues_nothing(kyc_api, pg_session_factory):  # noqa: F811
    client, _app, _settings = kyc_api
    _user, headers = _onboard(kyc_api, pg_session_factory, "no@example.test", match="no_match")
    assert _start(client, headers, id_type="bvn", selfie_image=SELFIE)["overall_status"] == (
        "rejected"
    )
    assert _jobs(pg_session_factory) == []


def test_job_retries_a_provider_failure_with_a_delay(pg_session_factory):
    user = _create_user(pg_session_factory, email="job-retry@example.com")
    _queue_job(pg_session_factory, user)
    provider = FakePaymentProvider(fail_on_create=True)

    _work(pg_session_factory, provider)
    [job] = _jobs(pg_session_factory)
    assert job.status == "pending"
    assert job.run_at > datetime.now(UTC) + timedelta(seconds=30)
    assert [a.status for a in _accounts(pg_session_factory)] == ["failed"]

    provider.fail_on_create = False
    _make_due(pg_session_factory)
    _work(pg_session_factory, provider)
    assert [j.status for j in _jobs(pg_session_factory)] == ["completed"]
    assert [a.status for a in _accounts(pg_session_factory)] == ["active"]


def test_job_waits_for_a_pending_account_to_go_stale(pg_session_factory):
    user = _create_user(pg_session_factory, email="job-wait@example.com")
    _abandoned_account(pg_session_factory, user)
    _queue_job(pg_session_factory, user)
    provider = FakePaymentProvider()

    _work(pg_session_factory, provider)
    [job] = _jobs(pg_session_factory)
    assert job.status == "pending"
    assert job.run_at > datetime.now(UTC) + timedelta(minutes=9)
    assert provider.calls == []

    _age_accounts(pg_session_factory)
    _make_due(pg_session_factory)
    _work(pg_session_factory, provider)
    assert [a.status for a in _accounts(pg_session_factory)] == ["active"]
    assert provider.calls == ["create_virtual_account"]


def test_job_does_nothing_for_a_user_who_is_no_longer_eligible(pg_session_factory):
    user = _create_user(pg_session_factory, email="gone@example.com")
    _queue_job(pg_session_factory, user)
    with pg_session_factory() as session:
        session.execute(update(User).where(User.id == user.id).values(status="suspended"))
        session.commit()
    provider = FakePaymentProvider()

    _work(pg_session_factory, provider)

    assert [(j.status, j.last_error) for j in _jobs(pg_session_factory)] == [
        ("completed", "ACCOUNT_INACTIVE")
    ]
    assert provider.calls == [] and _accounts(pg_session_factory) == []


def test_retry_after_a_lost_response_reads_the_account_back(
    kyc_api,  # noqa: F811
    pg_session_factory,
):
    client, app, _settings = kyc_api
    user = _create_user(pg_session_factory, email="lost@example.com")
    headers = _auth_headers(user, make_test_settings().JWT_SECRET)
    assigned: list[dict] = []
    posts = 0

    def paystack(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.url.path == "/customer":
            data: object = {"customer_code": "CUS_1", "id": 1}
        elif request.method == "GET":
            data = assigned
        else:
            posts += 1
            # Paystack assigns the account, but the answer never arrives.
            assigned.append(
                {"account_number": "0123456789", "bank": {"name": "Test Bank"}, "id": 5}
            )
            raise httpx.ReadTimeout("no reply", request=request)
        return httpx.Response(200, json={"status": True, "data": data})

    with httpx.Client(transport=httpx.MockTransport(paystack)) as upstream:
        app.state.payment_provider = PaystackPaymentAdapter(
            secret_key="sk_test_fixture", client=upstream
        )
        assert client.post("/api/v1/salary-account", headers=headers).status_code == 409
        pending = client.get("/api/v1/salary-account", headers=headers).json()
        assert (pending["status"], pending["retry_allowed"]) == ("pending", False)
        assert client.post("/api/v1/salary-account", headers=headers).status_code == 409

        _age_accounts(pg_session_factory)
        assert client.get("/api/v1/salary-account", headers=headers).json()["retry_allowed"]
        retried = client.post("/api/v1/salary-account", headers=headers)

    assert retried.status_code == 201, retried.text
    assert retried.json()["account_number"] == "0123456789"
    assert (retried.json()["status"], retried.json()["retry_allowed"]) == ("active", False)
    assert posts == 1
    assert len(_accounts(pg_session_factory)) == 1


def test_only_one_of_two_retries_takes_over_a_stale_account(pg_session_factory):
    user = _create_user(pg_session_factory, email="race@example.com")
    _abandoned_account(pg_session_factory, user)
    _age_accounts(pg_session_factory)
    release = threading.Event()

    class _Slow(FakePaymentProvider):
        def create_virtual_account(self, **kwargs):
            release.wait(timeout=5)
            return super().create_virtual_account(**kwargs)

    provider = _Slow()

    def attempt(_: int) -> str:
        try:
            service.provision_collection_account(
                pg_session_factory, payment_provider=provider, user=user
            )
        except ConflictError as exc:
            release.set()
            return exc.code
        return "provisioned"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(attempt, range(2)))

    assert results == ["PROVISIONING_IN_PROGRESS", "provisioned"]
    assert provider.calls == ["create_virtual_account"]


def test_an_account_the_provider_answered_for_is_not_retried(pg_session_factory):
    user = _create_user(pg_session_factory, email="conflict@example.com")
    _abandoned_account(pg_session_factory, user)
    with pg_session_factory() as session:
        session.execute(
            update(CollectionAccount).values(
                provider_account_id=str(uuid.uuid4()), last_error="already assigned"
            )
        )
        session.commit()
    _age_accounts(pg_session_factory)
    provider = FakePaymentProvider()

    try:
        service.provision_collection_account(
            pg_session_factory, payment_provider=provider, user=user
        )
    except ConflictError as exc:
        assert exc.code == "PROVISIONING_OUTCOME_UNKNOWN"
    else:
        raise AssertionError("expected a conflict")
    assert provider.calls == []
