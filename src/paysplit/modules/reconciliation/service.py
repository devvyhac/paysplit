"""Periodic reconciliation: ledger balances, abandoned jobs, stuck payouts and waiting salary.
It also queues the monthly split summaries once a month has ended.

Nothing here corrects a balance, moves money or calls a provider (the comparison with the
provider's records is read on demand, see `provider_report`). Work is only reported or put on
the outbox, where the job's own rules apply (a `processing` payout is verified by reference,
never submitted again; a split job splits each salary payment once).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from paysplit.common.logging import get_logger
from paysplit.modules.audit import service as audit_service
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry
from paysplit.modules.notifications.monthly_summary import queue_monthly_summaries

# Also registers every table these models point at, so the standalone worker can flush them.
from paysplit.modules.splits import service as split_service
from paysplit.modules.splits.models import BeneficiaryTransfer
from paysplit.worker import (
    DEFAULT_JOB_LEASE_SECONDS,
    DELIVERY_CLAIMED,
    DELIVERY_STATE_KEY,
    EMAIL_JOB_TYPES,
    JOB_TYPE_DISPATCH_TRANSFER,
    JOB_TYPE_EXECUTE_SPLIT,
    JOB_TYPE_VERIFY_TRANSFER,
    REGISTERED_JOB_TYPES,
    Job,
    enqueue_job,
)

logger = get_logger(__name__)

_MISMATCH_ACTION = "reconciliation.balance_mismatch"
_REQUEUE_KEY_PREFIX = "reconcile:"
_SWEEP_KEY_PREFIX = "sweep:"
_MAX_REQUEUE_DELAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class BalanceMismatch:
    account_id: uuid.UUID
    account_type: str
    cached_balance: int
    computed_balance: int


@dataclass(slots=True)
class ReconciliationReport:
    mismatches: list[BalanceMismatch] = field(default_factory=list)
    reclaimed_job_ids: list[uuid.UUID] = field(default_factory=list)
    dead_lettered_job_ids: list[uuid.UUID] = field(default_factory=list)
    requeued_transfer_ids: list[uuid.UUID] = field(default_factory=list)
    queued_payment_ids: list[uuid.UUID] = field(default_factory=list)
    summary_user_ids: list[uuid.UUID] = field(default_factory=list)


def find_balance_mismatches(session: Session) -> list[BalanceMismatch]:
    """Every account whose cached balance differs from the sum of its entries."""
    computed = func.coalesce(func.sum(LedgerEntry.signed_amount), 0)
    # One statement, so balances and entries come from the same snapshot.
    rows = session.execute(
        select(
            LedgerAccount.id,
            LedgerAccount.account_type,
            LedgerAccount.cached_balance,
            computed,
        )
        .outerjoin(LedgerEntry, LedgerEntry.account_id == LedgerAccount.id)
        .group_by(LedgerAccount.id)
        .having(LedgerAccount.cached_balance != computed)
        .order_by(LedgerAccount.id)
    ).all()
    return [
        BalanceMismatch(account_id, account_type, int(cached), int(total))
        for account_id, account_type, cached, total in rows
    ]


def check_balances(session: Session, report: ReconciliationReport) -> None:
    """Report every account whose cached balance differs from the sum of its entries."""
    for mismatch in find_balance_mismatches(session):
        account_id, account_type = mismatch.account_id, mismatch.account_type
        report.mismatches.append(mismatch)
        logger.error(
            "Ledger balance mismatch: account %s (%s) cached %s kobo, entries %s kobo",
            account_id,
            account_type,
            mismatch.cached_balance,
            mismatch.computed_balance,
        )
        details = {
            "account_type": account_type,
            "cached_balance_kobo": mismatch.cached_balance,
            "computed_balance_kobo": mismatch.computed_balance,
        }
        # The audit log is append-only: record a mismatch once, and again only if it changes.
        previous = session.scalar(
            select(AuditLog.metadata_json)
            .where(AuditLog.action == _MISMATCH_ACTION, AuditLog.target_id == str(account_id))
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
        if previous != details:
            audit_service.record(
                session,
                action=_MISMATCH_ACTION,
                actor_role="system",
                target_type="ledger_account",
                target_id=str(account_id),
                metadata=details,
            )


def reclaim_jobs(
    session: Session, report: ReconciliationReport, *, lease: timedelta, max_attempts: int
) -> None:
    """Release jobs whose worker stopped while they were `processing`."""
    cutoff = datetime.now(UTC) - lease
    jobs = session.scalars(
        select(Job)
        .where(
            Job.status == "processing",
            Job.job_type.in_(REGISTERED_JOB_TYPES),
            (Job.locked_at.is_(None)) | (Job.locked_at < cutoff),
        )
        .with_for_update(skip_locked=True)
    ).all()
    for job in jobs:
        # A missing state means the job was claimed before sends were tracked: assume sent.
        unknown_delivery = (
            job.job_type in EMAIL_JOB_TYPES
            and job.payload.get(DELIVERY_STATE_KEY) != DELIVERY_CLAIMED
        )
        job.locked_at = None
        if unknown_delivery:
            job.status = "dead_letter"
            job.last_error = "Worker stopped while sending; delivery unknown, not sent again"
            action = "reconciliation.email_delivery_unknown"
        elif job.attempts >= max_attempts:
            job.status = "dead_letter"
            job.last_error = "Worker stopped on every attempt"
            action = "reconciliation.job_dead_lettered"
        else:
            job.status = "pending"
            job.run_at = datetime.now(UTC)
            job.last_error = "Reclaimed after its worker stopped"
            action = "reconciliation.job_reclaimed"
        outcome = (
            report.reclaimed_job_ids if job.status == "pending" else report.dead_lettered_job_ids
        )
        outcome.append(job.id)
        logger.warning("Job %s (%s): %s", job.id, job.job_type, job.last_error)
        audit_service.record(
            session,
            action=action,
            actor_role="system",
            target_type="job",
            target_id=str(job.id),
            metadata={"job_type": job.job_type, "attempts": job.attempts},
        )


def requeue_transfers(session: Session, report: ReconciliationReport, *, lease: timedelta) -> None:
    """Give every unfinished payout that has no live job a new one."""
    now = datetime.now(UTC)
    transfers = session.scalars(
        select(BeneficiaryTransfer)
        .where(
            BeneficiaryTransfer.status.in_(("pending", "processing")),
            BeneficiaryTransfer.updated_at < now - lease,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for transfer in transfers:
        jobs = session.execute(
            select(Job.status, Job.updated_at, Job.idempotency_key).where(
                Job.job_type.in_((JOB_TYPE_DISPATCH_TRANSFER, JOB_TYPE_VERIFY_TRANSFER)),
                Job.payload["transfer_id"].as_string() == str(transfer.id),
            )
        ).all()
        if any(job.status in ("pending", "processing") for job in jobs):
            continue
        earlier = sum((job.idempotency_key or "").startswith(_REQUEUE_KEY_PREFIX) for job in jobs)
        # A payout whose jobs keep dying is retried less and less often.
        delay = min(_MAX_REQUEUE_DELAY, lease * 2 ** min(earlier, 20))
        if any(job.updated_at > now - delay for job in jobs):
            continue
        # `pending` has never reached the provider. Anything later is only looked up.
        job_type = (
            JOB_TYPE_DISPATCH_TRANSFER if transfer.status == "pending" else JOB_TYPE_VERIFY_TRANSFER
        )
        enqueue_job(
            session,
            job_type=job_type,
            payload={"transfer_id": str(transfer.id)},
            idempotency_key=f"{_REQUEUE_KEY_PREFIX}{transfer.id}:{earlier + 1}",
        )
        report.requeued_transfer_ids.append(transfer.id)
        logger.warning("Re-queued %s payout %s (%s)", transfer.status, transfer.id, job_type)
        audit_service.record(
            session,
            action="reconciliation.transfer_requeued",
            actor_role="system",
            target_type="beneficiary_transfer",
            target_id=str(transfer.id),
            metadata={"transfer_status": transfer.status, "job_type": job_type},
        )


def sweep_unsplit_salary(
    session: Session, report: ReconciliationReport, *, lease: timedelta
) -> None:
    """Queue a split for salary that was left waiting and whose owner can now be split.

    One job per user is enough: it splits every waiting payment, oldest first.
    """
    now = datetime.now(UTC)
    for payment in split_service.payments_ready_to_split(session):
        jobs = session.execute(
            select(Job.status, Job.updated_at, Job.idempotency_key).where(
                Job.job_type == JOB_TYPE_EXECUTE_SPLIT,
                Job.payload["user_id"].as_string() == str(payment.user_id),
            )
        ).all()
        if any(job.status in ("pending", "processing") for job in jobs):
            continue
        prefix = f"{_SWEEP_KEY_PREFIX}{payment.id}:"
        earlier = [job for job in jobs if (job.idempotency_key or "").startswith(prefix)]
        if earlier:
            # A payment that stays unsplit after a sweep is tried less and less often.
            delay = min(_MAX_REQUEUE_DELAY, lease * 2 ** min(len(earlier) - 1, 20))
            if any(job.updated_at > now - delay for job in earlier):
                continue
        enqueue_job(
            session,
            job_type=JOB_TYPE_EXECUTE_SPLIT,
            payload={"salary_payment_id": str(payment.id), "user_id": str(payment.user_id)},
            idempotency_key=f"{prefix}{len(earlier) + 1}",
        )
        report.queued_payment_ids.append(payment.id)
        logger.info("Queued a split for waiting salary payment %s", payment.id)
        audit_service.record(
            session,
            action="reconciliation.split_queued",
            actor_role="system",
            target_type="salary_payment",
            target_id=str(payment.id),
            metadata={"user_id": str(payment.user_id), "attempt": len(earlier) + 1},
        )


def send_monthly_summaries(session: Session, report: ReconciliationReport) -> None:
    """Queue last month's split summary emails; does nothing once that month is closed."""
    report.summary_user_ids.extend(queue_monthly_summaries(session, now=datetime.now(UTC)))


def reconcile(
    session_factory: sessionmaker[Session],
    *,
    lease_seconds: float = DEFAULT_JOB_LEASE_SECONDS,
    max_attempts: int = 5,
) -> ReconciliationReport:
    """Run every check, each in its own transaction so one failure does not stop the others."""
    report = ReconciliationReport()
    lease = timedelta(seconds=lease_seconds)
    steps: tuple[Callable[[Session], None], ...] = (
        lambda session: reclaim_jobs(session, report, lease=lease, max_attempts=max_attempts),
        lambda session: requeue_transfers(session, report, lease=lease),
        lambda session: sweep_unsplit_salary(session, report, lease=lease),
        lambda session: check_balances(session, report),
        lambda session: send_monthly_summaries(session, report),
    )
    for step in steps:
        try:
            with session_factory() as session:
                # Several workers may run this; one at a time keeps reports and jobs single.
                if session.scalar(
                    text("SELECT pg_try_advisory_xact_lock(hashtext('paysplit.reconciliation'))")
                ):
                    step(session)
                    session.commit()
        except Exception:
            logger.exception("Reconciliation step failed")
    return report
