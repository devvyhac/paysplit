"""Reconciliation: report balance mismatches, recover stuck jobs and payouts without repeats."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from tests.conftest import TEST_FERNET_KEY, make_test_settings
from tests.integration.test_mock_transfers import (
    _as_paystack_transfer,
    _mock_provider,
    _run_with_beneficiary,
    _run_worker,
)
from tests.integration.test_salary_collection import _StubEmailProvider
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

from paysplit.adapters.payment.port import PaymentProviderError
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.core.ledger_rules import AccountType
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger.models import LedgerAccount, LedgerTransaction
from paysplit.modules.ledger.service import get_or_create_system_account
from paysplit.modules.notifications.models import Notification
from paysplit.modules.reconciliation.service import reconcile
from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecution, TransferAttempt
from paysplit.worker import (
    JOB_TYPE_DISPATCH_TRANSFER,
    JOB_TYPE_EXECUTE_SPLIT,
    JOB_TYPE_SEND_EMAIL,
    JOB_TYPE_VERIFY_TRANSFER,
    Job,
    _claim_next_job,
    _process_transfer_job,
    enqueue_job,
    run_forever,
    run_once,
)


class _WorkerDied(BaseException):
    """Not an Exception, so nothing handles it: the job stays as a killed process leaves it."""


class _DiesAfterAccepting(SimulatedPaymentAdapter):
    def transfer(self, **kwargs):
        super().transfer(**kwargs)
        raise _WorkerDied


class _Outbox(_StubEmailProvider):
    def __init__(self) -> None:
        self.messages = []

    def send(self, message):
        self.messages.append(message)
        return super().send(message)


class _DiesSending(_StubEmailProvider):
    def send(self, message):
        super().send(message)
        raise _WorkerDied


class _NotFound(SimulatedPaymentAdapter):
    def verify_transfer(self, *, reference: str):
        self.calls.append("verify_transfer")
        raise PaymentProviderError(code="TRANSFER_NOT_FOUND", message="none")


@pytest.fixture(autouse=True)
def _worker_uses_test_key(split_api, monkeypatch):  # noqa: F811
    settings = split_api[3]
    monkeypatch.setattr("paysplit.common.config.get_settings", lambda: settings)


def _age(factory) -> None:
    """Move every job and transfer past any lease."""
    long_ago = datetime.now(UTC) - timedelta(days=3)
    with factory() as session:
        session.execute(update(Job).where(Job.locked_at.is_not(None)).values(locked_at=long_ago))
        session.execute(update(Job).values(updated_at=long_ago))
        session.execute(update(BeneficiaryTransfer).values(updated_at=long_ago))
        session.commit()


def _due(factory) -> None:
    with factory() as session:
        session.execute(update(Job).where(Job.status == "pending").values(run_at=datetime.now(UTC)))
        session.commit()


def _all(factory, model, *where):
    with factory() as session:
        return list(session.scalars(select(model).where(*where)))


def _transfer_jobs(factory):
    return _all(
        factory,
        Job,
        Job.job_type.in_((JOB_TYPE_DISPATCH_TRANSFER, JOB_TYPE_VERIFY_TRANSFER)),
    )


def _salary_balance(factory) -> int:
    with factory() as session:
        account = session.scalar(select(CollectionAccount))
        return session.get(LedgerAccount, account.ledger_account_id).cached_balance


def _assert_paid_once(factory) -> None:
    (transfer,) = _all(factory, BeneficiaryTransfer)
    assert transfer.status == "success"
    assert _salary_balance(factory) == 55_000
    with factory() as session:
        assert get_or_create_system_account(session, AccountType.PENDING_PAYOUT).cached_balance == 0
    settlements = _all(factory, Job, Job.idempotency_key == f"payout_receipt:{transfer.id}")
    assert len(settlements) == 1
    assert len(_all(factory, Notification, Notification.type == "payout_succeeded")) == 1


def test_wrong_cached_balance_is_reported_once_and_left_alone(
    split_api,  # noqa: F811
    pg_session_factory,
    caplog,
):
    _prepare(split_api, pg_session_factory, "recon-balance")
    assert reconcile(pg_session_factory).mismatches == []
    with pg_session_factory() as session:
        account = session.scalar(select(CollectionAccount))
        ledger_account = session.get(LedgerAccount, account.ledger_account_id)
        correct = ledger_account.cached_balance
        ledger_account.cached_balance = correct + 500
        session.commit()
        account_id = ledger_account.id
    transactions = len(_all(pg_session_factory, LedgerTransaction))

    (mismatch,) = reconcile(pg_session_factory).mismatches
    assert (mismatch.account_id, mismatch.cached_balance, mismatch.computed_balance) == (
        account_id,
        correct + 500,
        correct,
    )
    assert "Ledger balance mismatch" in caplog.text
    assert _salary_balance(pg_session_factory) == correct + 500
    assert len(_all(pg_session_factory, LedgerTransaction)) == transactions

    def _entries():
        return _all(
            pg_session_factory, AuditLog, AuditLog.action == "reconciliation.balance_mismatch"
        )

    (entry,) = _entries()
    assert entry.target_id == str(account_id)
    assert entry.metadata_json == {
        "account_type": "salary",
        "cached_balance_kobo": correct + 500,
        "computed_balance_kobo": correct,
    }
    assert len(reconcile(pg_session_factory).mismatches) == 1
    assert len(_entries()) == 1


def test_dispatch_lost_after_submission_is_verified_not_resubmitted(
    split_api,  # noqa: F811
    pg_session_factory,
):
    _run_with_beneficiary(split_api, pg_session_factory, "recon-dispatch")
    provider = _DiesAfterAccepting()
    with pytest.raises(_WorkerDied):
        run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
    (job,) = _transfer_jobs(pg_session_factory)
    assert job.status == "processing"

    # Still inside the lease: a slow worker is left alone.
    report = reconcile(pg_session_factory)
    assert (report.reclaimed_job_ids, report.requeued_transfer_ids) == ([], [])

    _age(pg_session_factory)
    report = reconcile(pg_session_factory)
    assert report.reclaimed_job_ids == [job.id]
    assert report.requeued_transfer_ids == []
    run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
    run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
    assert provider.calls == ["transfer", "verify_transfer"]
    _assert_paid_once(pg_session_factory)


def test_stalled_worker_cannot_dispatch_after_its_job_was_reclaimed(
    split_api,  # noqa: F811
    pg_session_factory,
):
    _run_with_beneficiary(split_api, pg_session_factory, "recon-fence")
    with pg_session_factory() as session:
        stale = _claim_next_job(session)
        while stale.job_type != JOB_TYPE_DISPATCH_TRANSFER:
            stale = _claim_next_job(session)
    _age(pg_session_factory)
    reconcile(pg_session_factory)

    provider = SimulatedPaymentAdapter()
    _process_transfer_job(pg_session_factory, stale, provider)
    assert provider.calls == []
    run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
    _process_transfer_job(pg_session_factory, stale, provider)
    assert provider.calls == ["transfer"]
    _assert_paid_once(pg_session_factory)


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_payout_without_a_job_is_requeued_once(split_api, pg_session_factory, status):  # noqa: F811
    _run_with_beneficiary(split_api, pg_session_factory, f"recon-{status}")
    with pg_session_factory() as session:
        session.scalar(select(BeneficiaryTransfer)).status = status
        session.execute(update(Job).values(status="dead_letter"))
        session.commit()
    # Recently touched work is not stuck yet.
    assert reconcile(pg_session_factory).requeued_transfer_ids == []

    _age(pg_session_factory)
    assert len(reconcile(pg_session_factory).requeued_transfer_ids) == 1
    assert reconcile(pg_session_factory).requeued_transfer_ids == []
    expected = JOB_TYPE_DISPATCH_TRANSFER if status == "pending" else JOB_TYPE_VERIFY_TRANSFER
    (job,) = [j for j in _transfer_jobs(pg_session_factory) if j.status == "pending"]
    assert job.job_type == expected

    provider = SimulatedPaymentAdapter()
    run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
    assert provider.calls == ["transfer" if status == "pending" else "verify_transfer"]
    _assert_paid_once(pg_session_factory)
    # A finished payout is never picked up again.
    _age(pg_session_factory)
    assert reconcile(pg_session_factory).requeued_transfer_ids == []


def test_failed_payout_is_not_requeued(split_api, pg_session_factory):  # noqa: F811
    _run_with_beneficiary(split_api, pg_session_factory, "recon-failed")
    (transfer,) = _all(pg_session_factory, BeneficiaryTransfer)
    provider = SimulatedPaymentAdapter({transfer.reference: "failed"})
    run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
    _age(pg_session_factory)
    assert reconcile(pg_session_factory).requeued_transfer_ids == []
    assert provider.calls == ["transfer"]


def test_interrupted_lookups_do_not_hasten_release(split_api, pg_session_factory):  # noqa: F811
    _run_with_beneficiary(split_api, pg_session_factory, "recon-not-found")
    with pg_session_factory() as session:
        transfer = session.scalar(select(BeneficiaryTransfer))
        transfer.status = "processing"
        for _ in range(5):
            session.add(
                TransferAttempt(
                    transfer_id=transfer.id,
                    attempt_type=JOB_TYPE_VERIFY_TRANSFER,
                    outcome="unknown",
                    detail="provider call starting",
                    created_at=datetime.now(UTC) - timedelta(minutes=3),
                )
            )
        session.commit()
    provider = _NotFound()
    for expected in ("processing", "processing", "failed"):
        _due(pg_session_factory)
        run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
        (transfer,) = _all(pg_session_factory, BeneficiaryTransfer)
        assert transfer.status == expected
    assert "transfer" not in provider.calls
    assert _salary_balance(pg_session_factory) == 75_000


class _LostRequest(_NotFound):
    """The submission times out and the provider never learns of the transfer."""

    def transfer(self, **kwargs):
        self.calls.append("transfer")
        raise TimeoutError("request lost")


class _Clock(datetime):
    """The worker's and the scheduler's time, moved by hand."""

    current: datetime

    @classmethod
    def now(cls, tz=None):
        return cls.current


@pytest.fixture
def clock(monkeypatch):
    _Clock.current = datetime.now(UTC)
    monkeypatch.setattr("paysplit.worker.datetime", _Clock)
    monkeypatch.setattr("paysplit.modules.splits.transfers.datetime", _Clock)
    return _Clock


def _submit_lost(split_api, factory, clock, name):  # noqa: F811
    """Dispatch a payout whose request is lost; returns the provider and submission time."""
    _run_with_beneficiary(split_api, factory, name)
    clock.current = submitted = datetime.now(UTC)
    provider = _LostRequest()
    run_once(factory, _StubEmailProvider(), transfer_provider=provider)
    return provider, submitted


def _look_up(factory, clock, at: datetime, provider) -> str:
    """Run the scheduled lookup at `at`; returns the transfer status afterwards."""
    clock.current = at
    with factory() as session:
        session.execute(update(Job).where(Job.status == "pending").values(run_at=at))
        session.commit()
    run_once(factory, _StubEmailProvider(), transfer_provider=provider)
    (transfer,) = _all(factory, BeneficiaryTransfer)
    return transfer.status


def _pending_lookups(factory) -> list[Job]:
    return [job for job in _transfer_jobs(factory) if job.status == "pending"]


def _assert_released_once(factory) -> None:
    (transfer,) = _all(factory, BeneficiaryTransfer)
    assert transfer.status == "failed"
    assert transfer.release_transaction_id is not None
    assert _salary_balance(factory) == 75_000
    with factory() as session:
        assert get_or_create_system_account(session, AccountType.PENDING_PAYOUT).cached_balance == 0
    assert _pending_lookups(factory) == []


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(minutes=2) - timedelta(microseconds=1), "processing"),
        (timedelta(minutes=2), "failed"),
    ],
)
def test_release_waits_two_minutes_from_submission(
    split_api,  # noqa: F811
    pg_session_factory,
    clock,
    age,
    expected,
):
    provider, submitted = _submit_lost(split_api, pg_session_factory, clock, "age-boundary")
    for seconds in (2, 10, 42):
        at = submitted + timedelta(seconds=seconds)
        assert _look_up(pg_session_factory, clock, at, provider) == "processing"
        assert len(_pending_lookups(pg_session_factory)) == 1

    assert _look_up(pg_session_factory, clock, submitted + age, provider) == expected
    assert provider.calls == ["transfer"] + ["verify_transfer"] * 4
    if expected == "failed":
        _assert_released_once(pg_session_factory)
    else:
        assert _salary_balance(pg_session_factory) == 55_000
        (job,) = _pending_lookups(pg_session_factory)
        assert job.job_type == JOB_TYPE_VERIFY_TRANSFER


def test_old_payout_still_needs_three_not_found_answers(
    split_api,  # noqa: F811
    pg_session_factory,
    clock,
):
    provider, submitted = _submit_lost(split_api, pg_session_factory, clock, "age-count")
    for hours, expected in ((1, "processing"), (2, "processing"), (3, "failed")):
        at = submitted + timedelta(hours=hours)
        assert _look_up(pg_session_factory, clock, at, provider) == expected
    _assert_released_once(pg_session_factory)


def test_scheduled_lookups_continue_until_release(
    split_api,  # noqa: F811
    pg_session_factory,
    clock,
):
    provider, submitted = _submit_lost(split_api, pg_session_factory, clock, "age-schedule")
    ages = []
    # Only the worker's own schedule moves the clock: each lookup runs when it falls due.
    while jobs := _pending_lookups(pg_session_factory):
        assert len(jobs) == 1 and len(ages) < 10
        clock.current = jobs[0].run_at
        ages.append(clock.current - submitted)
        run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)

    assert len(ages) > 3
    assert ages[-2] < timedelta(minutes=2) <= ages[-1] < timedelta(minutes=10)
    assert provider.calls == ["transfer"] + ["verify_transfer"] * len(ages)
    _assert_released_once(pg_session_factory)


def test_requeued_lookup_respects_the_two_minutes(
    split_api,  # noqa: F811
    pg_session_factory,
    clock,
):
    provider, submitted = _submit_lost(split_api, pg_session_factory, clock, "age-requeue")
    for seconds in (2, 10):
        _look_up(pg_session_factory, clock, submitted + timedelta(seconds=seconds), provider)

    def _lose_job_and_reconcile() -> None:
        with pg_session_factory() as session:
            session.execute(update(Job).where(Job.status == "pending").values(status="dead_letter"))
            session.commit()
        _age(pg_session_factory)
        assert len(reconcile(pg_session_factory).requeued_transfer_ids) == 1

    _lose_job_and_reconcile()
    at = submitted + timedelta(seconds=60)
    assert _look_up(pg_session_factory, clock, at, provider) == "processing"
    (job,) = _pending_lookups(pg_session_factory)
    assert job.job_type == JOB_TYPE_VERIFY_TRANSFER

    _lose_job_and_reconcile()
    at = submitted + timedelta(minutes=2)
    assert _look_up(pg_session_factory, clock, at, provider) == "failed"
    assert provider.calls.count("transfer") == 1
    _assert_released_once(pg_session_factory)


def test_attempt_that_never_reached_the_provider_does_not_start_the_clock(
    split_api,  # noqa: F811
    pg_session_factory,
    clock,
):
    _run_with_beneficiary(split_api, pg_session_factory, "age-mismatch")
    with pg_session_factory() as session:
        transfer = session.scalar(select(BeneficiaryTransfer))
        session.add(
            TransferAttempt(
                transfer_id=transfer.id,
                attempt_type=JOB_TYPE_DISPATCH_TRANSFER,
                outcome="unknown",
                detail="provider mode mismatch",
                created_at=datetime.now(UTC) - timedelta(hours=1),
            )
        )
        session.commit()
    clock.current = submitted = datetime.now(UTC)
    provider = _LostRequest()
    run_once(pg_session_factory, _StubEmailProvider(), transfer_provider=provider)
    for seconds in (2, 10, 42, 60):
        at = submitted + timedelta(seconds=seconds)
        assert _look_up(pg_session_factory, clock, at, provider) == "processing"


def test_payout_found_after_not_found_answers_is_paid_once(
    split_api,  # noqa: F811
    pg_session_factory,
    clock,
):
    provider, submitted = _submit_lost(split_api, pg_session_factory, clock, "age-late")
    for seconds in (2, 10, 42):
        _look_up(pg_session_factory, clock, submitted + timedelta(seconds=seconds), provider)
    # The request reaches the provider late, inside the wait.
    at = submitted + timedelta(seconds=90)
    assert _look_up(pg_session_factory, clock, at, SimulatedPaymentAdapter()) == "success"
    _assert_paid_once(pg_session_factory)
    assert _pending_lookups(pg_session_factory) == []


def test_requeued_payout_follows_the_mock_setting(split_api, pg_session_factory):  # noqa: F811
    _run_with_beneficiary(split_api, pg_session_factory, "recon-mock")
    _as_paystack_transfer(pg_session_factory, status="processing")
    with pg_session_factory() as session:
        session.execute(update(Job).values(status="dead_letter"))
        session.commit()
    _age(pg_session_factory)
    assert len(reconcile(pg_session_factory).requeued_transfer_ids) == 1
    # The mock adapter fails the test if Paystack is called.
    _run_worker(pg_session_factory, _mock_provider())
    _assert_paid_once(pg_session_factory)


def test_stuck_split_job_does_not_split_twice(split_api, pg_session_factory):  # noqa: F811
    _prepare(split_api, pg_session_factory, "recon-split")
    with pg_session_factory() as session:
        job = session.scalar(select(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT))
        job.status, job.attempts = "processing", 1
        job.locked_at = datetime.now(UTC) - timedelta(days=1)
        session.commit()
        job_id = job.id

    assert reconcile(pg_session_factory).reclaimed_job_ids == [job_id]
    run_once(pg_session_factory, _StubEmailProvider())
    assert len(_all(pg_session_factory, SplitExecution)) == 1
    balance = _salary_balance(pg_session_factory)

    # A second recovery of the same job finds the run already made.
    with pg_session_factory() as session:
        job = session.get(Job, job_id)
        job.status = "processing"
        job.locked_at = datetime.now(UTC) - timedelta(days=1)
        session.commit()
    reconcile(pg_session_factory)
    run_once(pg_session_factory, _StubEmailProvider())
    assert len(_all(pg_session_factory, SplitExecution)) == 1
    assert _salary_balance(pg_session_factory) == balance


def _email_job(factory, key: str) -> None:
    with factory() as session:
        enqueue_job(
            session,
            job_type=JOB_TYPE_SEND_EMAIL,
            idempotency_key=key,
            payload={"to": "a@example.com", "subject": "s", "html": "h", "text": "t"},
        )
        session.commit()


def test_email_lost_before_sending_is_sent_once(pg_session_factory):
    _email_job(pg_session_factory, "recon-unsent")
    with pg_session_factory() as session:
        _claim_next_job(session)
    _age(pg_session_factory)
    assert len(reconcile(pg_session_factory).reclaimed_job_ids) == 1
    outbox = _Outbox()
    run_once(pg_session_factory, outbox)
    run_once(pg_session_factory, outbox)
    assert len(outbox.messages) == 1


@pytest.mark.parametrize("legacy", [False, True])
def test_email_that_may_have_been_sent_is_not_repeated(pg_session_factory, legacy):
    _email_job(pg_session_factory, "recon-sent")
    if legacy:
        # Claimed by the code that did not record whether the send had started.
        with pg_session_factory() as session:
            job = session.scalar(select(Job))
            job.status, job.attempts = "processing", 1
            session.commit()
    else:
        with pytest.raises(_WorkerDied):
            run_once(pg_session_factory, _DiesSending())
    _age(pg_session_factory)
    report = reconcile(pg_session_factory)
    assert (len(report.dead_lettered_job_ids), report.reclaimed_job_ids) == (1, [])
    outbox = _Outbox()
    assert run_once(pg_session_factory, outbox) == 0
    assert outbox.messages == []
    with pg_session_factory() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "reconciliation.email_delivery_unknown")
            )
            == 1
        )


def test_job_that_keeps_killing_its_worker_is_dead_lettered(pg_session_factory):
    _email_job(pg_session_factory, "recon-poison")
    with pg_session_factory() as session:
        job = _claim_next_job(session)
    _age(pg_session_factory)
    assert reconcile(pg_session_factory, max_attempts=1).dead_lettered_job_ids == [job.id]


# Run the worker as __main__ and stop at the first idle sleep.
_RUN_WORKER = """
import runpy, sys, time
def stop(_seconds): sys.exit(0)
time.sleep = stop
runpy.run_module("paysplit.worker", run_name="__main__", alter_sys=True)
"""


def test_standalone_worker_reconciles_on_start(pg_session_factory, tmp_path):
    with pg_session_factory() as session:
        wrong = get_or_create_system_account(session, AccountType.PENDING_PAYOUT)
        wrong.cached_balance = 100
        enqueue_job(session, job_type=JOB_TYPE_EXECUTE_SPLIT, payload={}, idempotency_key="stuck")
        session.commit()
    with pg_session_factory() as session:
        _claim_next_job(session)
    _age(pg_session_factory)

    settings = make_test_settings()
    env = os.environ | {
        "APP_ENV": "test",
        "DATABASE_URL": settings.DATABASE_URL,
        "JWT_SECRET": settings.JWT_SECRET,
        "PII_ENCRYPTION_KEY": TEST_FERNET_KEY,
        "BREVO_API_KEY": settings.BREVO_API_KEY,
        "PAYMENT_PROVIDER": "simulator",
        "PAYOUT_FUNDING_MODE": "simulator",
        "PAYSTACK_MOCK_TRANSFERS": "false",
    }
    # tmp_path keeps the developer's .env out of the subprocess.
    subprocess.run(  # noqa: S603 - fixed command, this interpreter
        [sys.executable, "-c", _RUN_WORKER], env=env, cwd=tmp_path, timeout=60, check=True
    )

    actions = {entry.action for entry in _all(pg_session_factory, AuditLog)}
    assert {"reconciliation.balance_mismatch", "reconciliation.job_reclaimed"} <= actions


def test_embedded_loop_reconciles(pg_session_factory):
    with pg_session_factory() as session:
        get_or_create_system_account(session, AccountType.PENDING_PAYOUT).cached_balance = 100
        session.commit()
    stop = threading.Event()
    thread = threading.Thread(
        target=run_forever,
        args=(pg_session_factory, _StubEmailProvider()),
        kwargs={"stop_event": stop, "min_poll_seconds": 0.05},
    )
    thread.start()
    stop.wait(1.0)
    stop.set()
    thread.join(timeout=10)
    assert _all(pg_session_factory, AuditLog, AuditLog.action == "reconciliation.balance_mismatch")
