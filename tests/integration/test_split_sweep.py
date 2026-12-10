"""Catch-up sweep: waiting salary is split once its owner can be split, without job pile-up."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from tests.integration.test_salary_collection import _StubEmailProvider
from tests.integration.test_split_execution import (  # noqa: F401
    _prepare,
    _salary,
    split_api,
)

from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.reconciliation.service import reconcile
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits import service as split_service
from paysplit.modules.splits.models import SplitExecution
from paysplit.worker import JOB_TYPE_EXECUTE_SPLIT, Job, run_once


def _split_jobs(factory) -> list[Job]:
    with factory() as session:
        return list(
            session.scalars(
                select(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT).order_by(Job.created_at)
            )
        )


def _run_ids(factory) -> list:
    """The salary payments that have a run, in the order the runs were made."""
    with factory() as session:
        return list(
            session.scalars(
                select(SplitExecution.salary_payment_id).order_by(SplitExecution.created_at)
            )
        )


def _drain(factory) -> None:
    run_once(factory, _StubEmailProvider(), batch_size=50)


def _set(factory, model, **values) -> None:
    with factory() as session:
        session.execute(update(model).values(**values))
        session.commit()


# Each case: what keeps the owner from being split, and what lifts it.
_BLOCKERS = {
    "rule not active": (SplitRule, {"status": "draft"}, {"status": "active"}),
    "rule paused": (SplitRule, {"status": "paused"}, {"status": "active"}),
    "kyc not approved": (
        KycVerification,
        {"overall_status": "pending_review"},
        {"overall_status": "approved"},
    ),
    "user suspended": (User, {"status": "suspended"}, {"status": "active"}),
    "salary account not active": (CollectionAccount, {"status": "pending"}, {"status": "active"}),
    "other funding mode": (
        SalaryPayment,
        {"funding_provenance": "provider_verified"},
        {"funding_provenance": "simulated"},
    ),
}


@pytest.mark.parametrize("case", list(_BLOCKERS))
def test_waiting_salary_is_queued_only_once_the_owner_can_be_split(
    split_api,  # noqa: F811
    pg_session_factory,
    case,
):
    client, _user, headers, _settings = split_api
    _wallet_id, first = _prepare(split_api, pg_session_factory, "sweep-one")
    second = _salary(client, headers, pg_session_factory, "sweep-two", 300_000)
    model, blocked, lifted = _BLOCKERS[case]
    _set(pg_session_factory, model, **blocked)
    # The pay-in jobs run, split nothing and are done with.
    _drain(pg_session_factory)
    assert _run_ids(pg_session_factory) == []

    assert reconcile(pg_session_factory).queued_payment_ids == []
    assert len(_split_jobs(pg_session_factory)) == 2

    _set(pg_session_factory, model, **lifted)
    # One job for the user, for the oldest payment, however often the sweep runs.
    assert reconcile(pg_session_factory).queued_payment_ids == [first]
    assert reconcile(pg_session_factory).queued_payment_ids == []
    assert len(_split_jobs(pg_session_factory)) == 3

    _drain(pg_session_factory)
    assert _run_ids(pg_session_factory) == [first, second]
    assert reconcile(pg_session_factory).queued_payment_ids == []
    assert len(_split_jobs(pg_session_factory)) == 3


def test_sweep_leaves_a_waiting_pay_in_job_to_do_the_work(split_api, pg_session_factory):  # noqa: F811
    _prepare(split_api, pg_session_factory, "sweep-pending")
    assert reconcile(pg_session_factory).queued_payment_ids == []
    assert len(_split_jobs(pg_session_factory)) == 1


def test_a_payment_that_stays_unsplit_is_retried_less_and_less_often(
    split_api,  # noqa: F811
    pg_session_factory,
):
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "sweep-backoff")

    def finish_jobs(age: timedelta) -> None:
        """Mark every split job done, as a deferred run leaves it, that long ago."""
        _set(
            pg_session_factory,
            Job,
            status="completed",
            updated_at=datetime.now(UTC) - age,
        )

    def queued() -> list:
        return reconcile(pg_session_factory, lease_seconds=600).queued_payment_ids

    finish_jobs(timedelta())
    assert queued() == [payment_id]
    finish_jobs(timedelta(minutes=9))
    assert queued() == []
    finish_jobs(timedelta(minutes=11))
    assert queued() == [payment_id]
    finish_jobs(timedelta(minutes=19))
    assert queued() == []
    finish_jobs(timedelta(minutes=21))
    assert queued() == [payment_id]
    assert len(_split_jobs(pg_session_factory)) == 4


def test_two_workers_splitting_two_payments_of_one_user_do_not_deadlock(
    split_api,  # noqa: F811
    pg_session_factory,
    monkeypatch,
):
    client, _user, headers, _settings = split_api
    _wallet_id, first = _prepare(split_api, pg_session_factory, "lock-one")
    second = _salary(client, headers, pg_session_factory, "lock-two", 300_000)
    locked = threading.Event()
    original = split_service._unsplit_payments

    def slow(*args, **kwargs):
        # The first worker pauses here, holding its locks, while the second one starts.
        if not locked.is_set():
            locked.set()
            threading.Event().wait(1.0)
        return original(*args, **kwargs)

    monkeypatch.setattr(split_service, "_unsplit_payments", slow)

    def split(payment_id) -> None:
        with pg_session_factory() as session:
            split_service.execute_split(session, payment_id=payment_id, trigger="automatic")
            session.commit()

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(split, first)
        assert locked.wait(10)
        two = pool.submit(split, second)
        one.result(timeout=30)
        two.result(timeout=30)

    assert _run_ids(pg_session_factory) == [first, second]
