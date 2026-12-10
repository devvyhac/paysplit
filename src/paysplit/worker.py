"""Postgres-backed transactional outbox (`jobs`) and email worker (`AD-2`, `AD-4`, `AD-8`)."""

from __future__ import annotations

import html
import json
import sys
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, Session, mapped_column, sessionmaker, validates

from paysplit.adapters.email.port import EmailDeliveryError, EmailMessage, EmailProvider
from paysplit.adapters.payment.port import MOCK_TRANSFER_ID_PREFIX, OTP_REQUIRED_DETAIL
from paysplit.common.db import Base, TimestampMixin
from paysplit.common.logging import get_logger, scrub_string

logger = get_logger(__name__)

# `python -m paysplit.worker` runs this file as __main__. Without the alias, modules that import
# paysplit.worker would define the jobs table a second time and every split or transfer job fails.
if __name__ == "__main__":
    sys.modules["paysplit.worker"] = sys.modules[__name__]

JOB_TYPE_SEND_EMAIL = "send_email"
JOB_TYPE_KYC_NOTIFICATION = "kyc_notification"
JOB_TYPE_EXECUTE_SPLIT = "execute_split"
JOB_TYPE_SIMULATED_PAY_IN = "simulated_pay_in"
JOB_TYPE_DISPATCH_TRANSFER = "dispatch_transfer"
JOB_TYPE_VERIFY_TRANSFER = "verify_transfer"
JOB_TYPE_PROVISION_ACCOUNT = "provision_salary_account"
REGISTERED_JOB_TYPES: frozenset[str] = frozenset(
    {
        JOB_TYPE_SEND_EMAIL,
        JOB_TYPE_KYC_NOTIFICATION,
        JOB_TYPE_EXECUTE_SPLIT,
        JOB_TYPE_DISPATCH_TRANSFER,
        JOB_TYPE_VERIFY_TRANSFER,
        JOB_TYPE_PROVISION_ACCOUNT,
    }
)


# An email cannot be looked up at the provider afterwards, so these jobs record whether the send
# started: "claimed" is safe to run again after a crash, "sending" may already be delivered.
EMAIL_JOB_TYPES: frozenset[str] = frozenset({JOB_TYPE_SEND_EMAIL, JOB_TYPE_KYC_NOTIFICATION})
DELIVERY_STATE_KEY = "delivery_state"
DELIVERY_CLAIMED = "claimed"
DELIVERY_SENDING = "sending"
# These emails carry a link or code that signs in or resets a password. Their bodies are dropped
# as soon as the job is finished.
SECRET_EMAIL_TEMPLATES: frozenset[str] = frozenset({"password_reset", "email_verify"})
DEFAULT_JOB_LEASE_SECONDS = 600.0
DEFAULT_RECONCILIATION_INTERVAL_SECONDS = 300.0


class Job(TimestampMixin, Base):
    """Transactional outbox & background job queue row claimed via FOR UPDATE SKIP LOCKED."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'dead_letter')",
            name="ck_jobs_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    job_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    @validates("status")
    def _purge_secret_body(self, _key: str, status: str) -> str:
        """Every path that finishes a job passes here, whether it was sent or given up on."""
        payload = self.payload or {}
        if status in ("completed", "dead_letter") and (
            payload.get("template") in SECRET_EMAIL_TEMPLATES
        ):
            self.payload = {k: v for k, v in payload.items() if k not in ("html", "text")}
        return status


class EmailLog(Base):
    """Immutable log of outbound email delivery attempts (with masked recipient)."""

    __tablename__ = "email_logs"
    __table_args__ = (CheckConstraint("status IN ('sent', 'failed')", name="ck_email_logs_status"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    template: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient_masked: Mapped[str] = mapped_column(String(320), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


def mask_email(email: str) -> str:
    """Mask an email address for safe storage in logs (e.g. a***@example.com)."""
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    prefix = local[0] if local else "*"
    return f"{prefix}***@{domain}"


def enqueue_job(
    session: Session,
    *,
    job_type: str,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
    run_at: datetime | None = None,
) -> Job:
    """Add a job to the outbox within the caller's open DB transaction (AD-4)."""
    job = Job(
        job_type=job_type,
        payload=payload,
        idempotency_key=idempotency_key,
        status="pending",
        run_at=run_at or datetime.now(UTC),
    )
    session.add(job)
    return job


def _claim_next_job(
    session: Session, job_types: frozenset[str] = REGISTERED_JOB_TYPES
) -> Job | None:
    """Claim one due pending job using FOR UPDATE SKIP LOCKED."""
    now = datetime.now(UTC)
    stmt = (
        select(Job)
        .where(
            Job.status == "pending",
            Job.run_at <= now,
            Job.job_type.in_(job_types),
        )
        .order_by(Job.run_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = session.scalars(stmt).first()
    if job is None:
        return None
    job.status = "processing"
    job.locked_at = now
    job.attempts += 1
    if job.job_type in EMAIL_JOB_TYPES:
        job.payload = {**job.payload, DELIVERY_STATE_KEY: DELIVERY_CLAIMED}
    session.commit()
    return job


def _owned_job(session: Session, job: Job) -> Job | None:
    """Lock the job row if this claim still holds it; None once it was reclaimed."""
    db_job = session.scalar(
        select(Job)
        .where(Job.id == job.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if db_job is None or db_job.status != "processing" or db_job.attempts != job.attempts:
        return None
    return db_job


def _start_delivery(session_factory: sessionmaker[Session], job: Job) -> bool:
    """Commit that the send is starting. False means another worker owns the job now."""
    with session_factory() as session:
        db_job = _owned_job(session, job)
        if db_job is None:
            return False
        db_job.payload = {**db_job.payload, DELIVERY_STATE_KEY: DELIVERY_SENDING}
        session.commit()
    return True


def _process_email_job(
    session_factory: sessionmaker[Session],
    email_provider: EmailProvider,
    job: Job,
    *,
    max_attempts: int,
) -> None:
    """Execute an email job outside any DB transaction (AD-2), then record outcome."""
    payload = job.payload
    to_email = str(payload["to"])
    message = EmailMessage(
        to=to_email,
        subject=str(payload["subject"]),
        html=str(payload["html"]),
        text=str(payload["text"]),
        idempotency_key=job.idempotency_key,
    )
    user_id_raw = payload.get("user_id")
    user_id = uuid.UUID(str(user_id_raw)) if user_id_raw else None
    template = str(payload.get("template", "transactional"))

    provider_name = getattr(email_provider, "provider_name", "email")
    result = None
    if not _start_delivery(session_factory, job):
        return
    try:
        result = email_provider.send(message)
        with session_factory() as session:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.status = "completed"
                db_job.locked_at = None
                db_job.last_error = None
            session.add(
                EmailLog(
                    job_id=job.id,
                    user_id=user_id,
                    template=template,
                    recipient_masked=mask_email(to_email),
                    provider=result.provider,
                    provider_message_id=result.provider_message_id,
                    status="sent",
                )
            )
            session.commit()
    except EmailDeliveryError as exc:
        scrubbed_err = scrub_string(str(exc))[:1000]
        with session_factory() as session:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.locked_at = None
                db_job.last_error = scrubbed_err
                if exc.retryable and db_job.attempts < max_attempts:
                    backoff = min(300, 2**db_job.attempts)
                    db_job.status = "pending"
                    db_job.run_at = datetime.now(UTC) + timedelta(seconds=backoff)
                else:
                    db_job.status = "dead_letter"
            session.add(
                EmailLog(
                    job_id=job.id,
                    user_id=user_id,
                    template=template,
                    recipient_masked=mask_email(to_email),
                    provider=provider_name,
                    status="failed",
                    error_message=scrubbed_err,
                )
            )
            session.commit()
    except Exception as exc:
        scrubbed_err = scrub_string(f"{type(exc).__name__}: {exc}")[:1000]
        with session_factory() as session:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.locked_at = None
                db_job.last_error = scrubbed_err
                if db_job.attempts < max_attempts:
                    backoff = min(300, 2**db_job.attempts)
                    db_job.status = "pending"
                    db_job.run_at = datetime.now(UTC) + timedelta(seconds=backoff)
                else:
                    db_job.status = "dead_letter"
            session.add(
                EmailLog(
                    job_id=job.id,
                    user_id=user_id,
                    template=template,
                    recipient_masked=mask_email(to_email),
                    provider=provider_name,
                    status="failed",
                    error_message=scrubbed_err,
                )
            )
            session.commit()


def _process_kyc_notification_job(
    session_factory: sessionmaker[Session],
    email_provider: EmailProvider,
    job: Job,
    *,
    max_attempts: int,
) -> None:
    """Send a KYC status notification email outside any DB transaction (AD-2)."""
    from paysplit.modules.auth.models import User

    payload = job.payload
    user_id_raw = payload.get("user_id")
    overall_status = str(payload.get("overall_status", "updated")).replace("_", " ")
    if not user_id_raw:
        with session_factory() as session:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.status = "dead_letter"
                db_job.locked_at = None
                db_job.last_error = "Missing user_id in kyc_notification payload"
                session.commit()
        return

    try:
        user_id = uuid.UUID(str(user_id_raw))
    except ValueError:
        with session_factory() as session:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.status = "dead_letter"
                db_job.locked_at = None
                db_job.last_error = "Invalid user_id in kyc_notification payload"
                session.commit()
        return
    with session_factory() as session:
        user = session.get(User, user_id)
        if user is None:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.status = "dead_letter"
                db_job.locked_at = None
                db_job.last_error = "User not found for kyc_notification"
                session.commit()
            return
        to_email = user.email
        first_name = user.first_name

    safe_first_name = html.escape(first_name)
    safe_status = html.escape(overall_status)
    message = EmailMessage(
        to=to_email,
        subject=f"PaySplit KYC Verification Update: {overall_status}",
        html=(
            f"<p>Hi {safe_first_name}, your KYC verification status is now "
            f"<strong>{safe_status}</strong>.</p>"
        ),
        text=f"Hi {first_name}, your KYC verification status is now {overall_status}.",
        idempotency_key=job.idempotency_key,
    )
    provider_name = getattr(email_provider, "provider_name", "email")
    if not _start_delivery(session_factory, job):
        return
    try:
        result = email_provider.send(message)
        with session_factory() as session:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.status = "completed"
                db_job.locked_at = None
                db_job.last_error = None
            session.add(
                EmailLog(
                    job_id=job.id,
                    user_id=user_id,
                    template="kyc_notification",
                    recipient_masked=mask_email(to_email),
                    provider=result.provider,
                    provider_message_id=result.provider_message_id,
                    status="sent",
                )
            )
            session.commit()
    except (EmailDeliveryError, Exception) as exc:
        retryable = getattr(exc, "retryable", True)
        scrubbed_err = scrub_string(f"{type(exc).__name__}: {exc}")[:1000]
        with session_factory() as session:
            db_job = session.get(Job, job.id)
            if db_job is not None:
                db_job.locked_at = None
                db_job.last_error = scrubbed_err
                if retryable and db_job.attempts < max_attempts:
                    backoff = min(300, 2**db_job.attempts)
                    db_job.status = "pending"
                    db_job.run_at = datetime.now(UTC) + timedelta(seconds=backoff)
                else:
                    db_job.status = "dead_letter"
            session.add(
                EmailLog(
                    job_id=job.id,
                    user_id=user_id,
                    template="kyc_notification",
                    recipient_masked=mask_email(to_email),
                    provider=provider_name,
                    status="failed",
                    error_message=scrubbed_err,
                )
            )
            session.commit()


def _process_due_simulated_pay_in(session: Session, provider: Any, *, max_attempts: int) -> bool:
    from paysplit.modules.salary.models import SimulatedPayIn
    from paysplit.modules.salary.simulator_service import deliver_pay_in

    job = session.scalar(
        select(Job)
        .where(
            Job.status == "pending",
            Job.job_type == JOB_TYPE_SIMULATED_PAY_IN,
            Job.run_at <= datetime.now(UTC),
        )
        .order_by(Job.run_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return False

    reference = str(job.payload.get("reference", ""))
    pay_in = session.get(SimulatedPayIn, reference, with_for_update=True)
    job.attempts += 1
    if pay_in is None:
        job.status = "dead_letter"
        job.last_error = "Simulated pay-in request not found"
        session.commit()
        return True

    try:
        # The job lock, salary credit and job completion share one transaction. A stopped
        # process rolls them back together, leaving the job eligible for another worker.
        with session.begin_nested():
            outcome = deliver_pay_in(session, pay_in, provider=provider)
            if outcome == "scheduled":
                job.run_at = pay_in.scheduled_at
            else:
                job.status = "completed"
                job.last_error = None
    except Exception as exc:
        logger.exception("Simulated pay-in delivery failed for %s", pay_in.reference)
        job.last_error = scrub_string(f"{type(exc).__name__}: {exc}")[:1000]
        if job.attempts >= max_attempts:
            job.status = "dead_letter"
            pay_in.status = "failed"
            pay_in.failure_code = "SIMULATOR_DELIVERY_FAILED"
        else:
            job.run_at = datetime.now(UTC) + timedelta(seconds=min(300, 2**job.attempts))
    session.commit()
    return True


def _process_split_job(
    session_factory: sessionmaker[Session], job: Job, *, max_attempts: int
) -> None:
    """Run authoritative payment data through the same transaction as Run Now."""
    from paysplit.modules.salary.models import SalaryPayment
    from paysplit.modules.splits import service as split_service

    payment_id_raw = job.payload.get("salary_payment_id")
    with session_factory() as session:
        db_job = session.get(Job, job.id)
        try:
            payment_id = uuid.UUID(str(payment_id_raw))
            payment = session.get(SalaryPayment, payment_id)
            if payment is None or payment.user_id is None:
                if db_job is not None:
                    db_job.status = "completed"
                session.commit()
                return
            from paysplit.common.config import get_settings

            split_service.execute_split(
                session,
                payment_id=payment.id,
                trigger="automatic",
                pii_encryption_key=get_settings().PII_ENCRYPTION_KEY,
            )
            if db_job is not None:
                db_job.status = "completed"
                db_job.locked_at = None
                db_job.last_error = None
            session.commit()
        except Exception as exc:
            session.rollback()
            with session_factory() as retry_session:
                retry_job = retry_session.get(Job, job.id)
                if retry_job is not None:
                    retry_job.last_error = scrub_string(f"{type(exc).__name__}: {exc}")[:1000]
                    retry_job.locked_at = None
                    if retry_job.attempts < max_attempts:
                        retry_job.status = "pending"
                        retry_job.run_at = datetime.now(UTC) + timedelta(
                            seconds=min(300, 2**retry_job.attempts)
                        )
                    else:
                        retry_job.status = "dead_letter"
                    retry_session.commit()


def _process_provision_job(
    session_factory: sessionmaker[Session], job: Job, provider: Any, *, max_attempts: int
) -> None:
    """Open the salary account of a newly verified user through the same path as the API."""
    from paysplit.common.errors import ForbiddenError
    from paysplit.modules.auth.models import User
    from paysplit.modules.collection_accounts import service as account_service

    error: str | None = None
    retry_in: timedelta | None = None
    try:
        with session_factory() as session:
            user = session.get(User, uuid.UUID(str(job.payload.get("user_id"))))
        if user is not None:
            account_service.provision_collection_account(
                session_factory, payment_provider=provider, user=user
            )
    except ForbiddenError as exc:
        # No longer verified or active: nothing to open, and retrying would not change that.
        error = exc.code
    except Exception as exc:
        error = scrub_string(f"{type(exc).__name__}: {exc}")[:1000]
        # Another attempt holds the account, or its outcome is unknown: wait until it is stale.
        if getattr(exc, "code", "") in {
            "PROVISIONING_IN_PROGRESS",
            "PROVISIONING_OUTCOME_UNKNOWN",
        }:
            retry_in = account_service.PENDING_STALE_AFTER
        else:
            retry_in = timedelta(minutes=min(60, 2 ** (job.attempts - 1)))

    with session_factory() as session:
        db_job = _owned_job(session, job)
        if db_job is None:
            return
        db_job.locked_at = None
        db_job.last_error = error
        if retry_in is None:
            db_job.status = "completed"
        elif db_job.attempts < max_attempts:
            db_job.status = "pending"
            db_job.run_at = datetime.now(UTC) + retry_in
        else:
            db_job.status = "dead_letter"
            logger.error("Salary account provisioning gave up on job %s: %s", job.id, error)
        session.commit()


_DEFINITE_FAILURE_CODES = frozenset(
    {"INVALID_BANK_ACCOUNT", "INVALID_TRANSFER", "PAYMENT_PROVIDER_NOT_CONFIGURED"}
)
_MAX_NOT_FOUND_VERIFIES = 3
_NOT_FOUND_DETAIL = "TRANSFER_NOT_FOUND"
# Release also needs this long since submission: a request can reach the provider late.
_MIN_NOT_FOUND_AGE = timedelta(minutes=2)
# Written in the commit that precedes every provider call; the first one marks submission.
_CALL_STARTING_DETAIL = "provider call starting"


def _process_transfer_job(session_factory: sessionmaker[Session], job: Job, provider: Any) -> None:
    """Dispatch/verify outside DB transactions; ambiguous results remain reserved."""
    from paysplit.common.errors import AppError, ForbiddenError
    from paysplit.modules.auth.models import User
    from paysplit.modules.collection_accounts.models import CollectionAccount
    from paysplit.modules.kyc import service as kyc_service
    from paysplit.modules.splits.models import BeneficiaryTransfer, FundingMode, TransferAttempt
    from paysplit.modules.splits.transfers import apply_outcome

    with session_factory() as session:
        transfer_id = uuid.UUID(str(job.payload.get("transfer_id")))
        transfer_hint = session.get(BeneficiaryTransfer, transfer_id)
        if transfer_hint is None:
            db_job = session.get(Job, job.id)
            if db_job:
                db_job.status = "dead_letter"
                db_job.last_error = "Transfer not found"
            session.commit()
            return
        user = session.scalar(
            select(User).where(User.id == transfer_hint.user_id).with_for_update()
        )
        transfer = session.scalar(
            select(BeneficiaryTransfer)
            .where(BeneficiaryTransfer.id == transfer_id)
            .with_for_update()
            # The hint above is cached; without this a status committed meanwhile is not seen.
            .execution_options(populate_existing=True)
        )
        db_job = _owned_job(session, job)
        if db_job is None:
            # Reclaimed while this worker was stalled: the new owner handles the transfer.
            return
        if transfer is None:
            if db_job:
                db_job.status = "dead_letter"
                db_job.last_error = "Transfer not found"
            session.commit()
            return
        if transfer.status in {"success", "failed", "reversed"}:
            if db_job:
                db_job.status = "completed"
                db_job.locked_at = None
            session.commit()
            return
        funding_mode = session.get(FundingMode, 1)
        expected = (
            ("simulator", "simulated", "simulator"),
            ("verified_funds", "provider_verified", "paystack"),
        )
        if (
            funding_mode is None
            or (funding_mode.mode, transfer.funding_provenance, transfer.provider) not in expected
            or provider is None
            or getattr(provider, "provider_name", None) != transfer.provider
        ):
            if db_job:
                db_job.status = "dead_letter"
                db_job.locked_at = None
                db_job.last_error = "No payout adapter is configured for this transfer"
            session.add(
                TransferAttempt(
                    transfer_id=transfer.id,
                    attempt_type=job.job_type,
                    outcome="unknown",
                    detail="provider mode mismatch",
                )
            )
            session.commit()
            return
        provider_name = transfer.provider
        provider_env = transfer.provider_environment
        amount_kobo = transfer.amount_kobo
        currency = transfer.currency
        routing: dict[str, str] = {}
        if provider_name != "simulator":
            from paysplit.common.config import get_settings
            from paysplit.common.security import decrypt_pii

            key = get_settings().PII_ENCRYPTION_KEY
            snapshot = json.loads(decrypt_pii(transfer.routing_snapshot_encrypted, key))
            routing = {
                "bank_code": snapshot["bank_code"],
                "account_name": snapshot["account_name"],
                "account_number": decrypt_pii(snapshot["account_number_encrypted"], key),
            }
        reference = transfer.reference
        # A recovered dispatch job that already crossed the submission boundary
        # verifies by stable reference; it never blindly submits again.
        verify_only = job.job_type == JOB_TYPE_VERIFY_TRANSFER or transfer.status == "processing"
        if job.job_type == JOB_TYPE_DISPATCH_TRANSFER and transfer.status == "pending":
            account = session.scalar(
                select(CollectionAccount)
                .where(CollectionAccount.user_id == transfer.user_id)
                .with_for_update()
            )
            try:
                if user is None or user.status != "active":
                    raise ValueError("account is not active")
                if account is None or account.status != "active":
                    raise ValueError("salary account is not active")
                kyc_service.assert_kyc_approved(
                    session, user, action="beneficiary_payout", for_update=True
                )
                from paysplit.core.kyc_types import RestrictedActionKind
                from paysplit.modules.splits import service as split_service

                now = datetime.now(UTC)
                daily, monthly = split_service._usage(
                    session, user.id, now, exclude_transfer_id=transfer.id
                )
                kyc_service.assert_can_disburse(
                    session,
                    user,
                    transfer.amount_kobo,
                    RestrictedActionKind.BENEFICIARY_PAYOUT,
                    daily_spent_kobo=daily,
                    monthly_spent_kobo=monthly,
                    for_update=True,
                )
                # The last gate before money leaves: balances credited by test pay-ins may
                # only be paid out in Paystack's sandbox.
                if (
                    provider_name == "paystack"
                    and not getattr(provider, "test_mode", False)
                    and split_service.holds_test_money(session, user.id)
                ):
                    logger.error("Refused payout %s: test pay-in funds, live provider", transfer.id)
                    raise ForbiddenError(
                        code="TEST_FUNDS_NOT_PAYABLE",
                        message="Test pay-in funds can only be paid out in the sandbox.",
                    )
            except (AppError, ValueError) as exc:
                session.add(
                    TransferAttempt(
                        transfer_id=transfer.id,
                        attempt_type=job.job_type,
                        outcome="failed",
                        detail=getattr(exc, "code", "ELIGIBILITY_REVOKED"),
                    )
                )
                apply_outcome(
                    session,
                    reference=transfer.reference,
                    outcome="failed",
                    source_provider=provider_name,
                    source_environment=provider_env,
                    amount_kobo=amount_kobo,
                    currency=currency,
                )
                if db_job:
                    db_job.status = "completed"
                    db_job.locked_at = None
                session.commit()
                return
            transfer.status = "processing"
        called_at = datetime.now(UTC)
        session.add(
            TransferAttempt(
                transfer_id=transfer.id,
                attempt_type=job.job_type,
                outcome="unknown",
                detail=_CALL_STARTING_DETAIL,
                # Not the server default, which is when the transaction began, before lock waits.
                created_at=called_at,
            )
        )
        session.commit()
    result = None
    error = None
    try:
        if not verify_only:
            result = provider.transfer(
                reference=reference,
                amount_kobo=amount_kobo,
                currency=currency,
                routing=routing,
            )
        else:
            result = provider.verify_transfer(reference=reference)
        status = result.status
        if result.detail and (status == "failed" or result.detail == OTP_REQUIRED_DETAIL):
            error = result.detail[:240]
    except TimeoutError:
        status, error = "processing", "timeout after provider acceptance"
    except Exception as exc:
        code = getattr(exc, "code", "")
        status, error = "processing", scrub_string(f"{type(exc).__name__}: {exc}")[:240]
        if code in _DEFINITE_FAILURE_CODES and not verify_only:
            # The provider refused before accepting anything, so the reservation is released.
            status = "failed"
        elif code == _NOT_FOUND_DETAIL and verify_only:
            error = f"{_NOT_FOUND_DETAIL}: the provider has no transfer with this reference"
            # Count only earlier "not found" answers: interrupted or unanswered lookups also
            # leave attempt rows and must not bring the release of the money closer.
            with session_factory() as check:
                not_found, held_for_approval, submitted_at = check.execute(
                    select(
                        func.count().filter(TransferAttempt.detail.startswith(_NOT_FOUND_DETAIL)),
                        func.count().filter(TransferAttempt.detail == OTP_REQUIRED_DETAIL),
                        func.min(TransferAttempt.created_at).filter(
                            TransferAttempt.detail == _CALL_STARTING_DETAIL
                        ),
                    ).where(TransferAttempt.transfer_id == transfer_id)
                ).one()
            # Never created at the provider (e.g. the request was lost): stop retrying. Until
            # both limits are met the transfer stays `processing` and is looked up again.
            # A transfer the provider once held for approval did reach it, so "not found"
            # is not proof that nothing was sent: it stays reserved.
            if (
                not held_for_approval
                and not_found + 1 >= _MAX_NOT_FOUND_VERIFIES
                and called_at - submitted_at >= _MIN_NOT_FOUND_AGE
            ):
                status = "failed"
    with session_factory() as session:
        locked = session.scalar(
            select(BeneficiaryTransfer)
            .where(BeneficiaryTransfer.id == transfer_id)
            .with_for_update()
        )
        if locked:
            provider_transfer_id = getattr(result, "provider_transfer_id", None)
            # A mocked lookup of a transfer Paystack really accepted keeps the real id.
            if locked.provider_transfer_id and str(provider_transfer_id).startswith(
                MOCK_TRANSFER_ID_PREFIX
            ):
                provider_transfer_id = None
            session.add(
                TransferAttempt(
                    transfer_id=locked.id,
                    attempt_type=JOB_TYPE_VERIFY_TRANSFER
                    if verify_only
                    else JOB_TYPE_DISPATCH_TRANSFER,
                    outcome="timeout"
                    if error and "timeout" in error
                    else "accepted"
                    if status == "success"
                    else "failed"
                    if status == "failed"
                    else "unknown",
                    detail=error or status,
                )
            )
            if result is not None and result.reference != reference:
                raise ValueError("provider reference mismatch")
            apply_outcome(
                session,
                reference=reference,
                outcome=status,
                provider_transfer_id=provider_transfer_id,
                source_provider=provider_name,
                source_environment=provider_env,
                amount_kobo=amount_kobo,
                currency=currency,
                verified=verify_only,
                awaiting_approval=None if result is None else result.detail == OTP_REQUIRED_DETAIL,
            )
        db_job = session.get(Job, job.id)
        if db_job:
            db_job.status = "completed"
            db_job.locked_at = None
            db_job.last_error = error
        session.commit()


def run_once(
    session_factory: sessionmaker[Session],
    email_provider: EmailProvider,
    *,
    max_attempts: int = 5,
    batch_size: int = 20,
    simulator_enabled: bool = False,
    transfer_provider: Any | None = None,
    account_provider: Any | None = None,
) -> int:
    """Claim and process up to `batch_size` due jobs. Returns count processed.

    Without an `account_provider`, salary account jobs are left queued: there is no safe default
    for the provider that opens real bank accounts.
    """
    job_types = REGISTERED_JOB_TYPES
    if simulator_enabled:
        from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter

        pay_in_provider = account_provider or SimulatedPaymentAdapter()
    if account_provider is None:
        job_types = job_types - {JOB_TYPE_PROVISION_ACCOUNT}
    processed = 0
    for _ in range(batch_size):
        with session_factory() as session:
            if simulator_enabled and _process_due_simulated_pay_in(
                session, pay_in_provider, max_attempts=max_attempts
            ):
                processed += 1
                continue
            job = _claim_next_job(session, job_types)
        if job is None:
            break
        if job.job_type == JOB_TYPE_SEND_EMAIL:
            _process_email_job(
                session_factory,
                email_provider,
                job,
                max_attempts=max_attempts,
            )
        elif job.job_type == JOB_TYPE_KYC_NOTIFICATION:
            _process_kyc_notification_job(
                session_factory,
                email_provider,
                job,
                max_attempts=max_attempts,
            )
        elif job.job_type == JOB_TYPE_EXECUTE_SPLIT:
            _process_split_job(session_factory, job, max_attempts=max_attempts)
        elif job.job_type in {JOB_TYPE_DISPATCH_TRANSFER, JOB_TYPE_VERIFY_TRANSFER}:
            if transfer_provider is None:
                from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter

                transfer_provider = SimulatedPaymentAdapter()
            _process_transfer_job(session_factory, job, transfer_provider)
        elif job.job_type == JOB_TYPE_PROVISION_ACCOUNT:
            _process_provision_job(
                session_factory, job, account_provider, max_attempts=max_attempts
            )
        else:
            with session_factory() as session:
                db_job = session.get(Job, job.id)
                if db_job is not None:
                    db_job.status = "dead_letter"
                    db_job.last_error = f"Unsupported job_type: {job.job_type}"
                    session.commit()
        processed += 1
    return processed


def run_forever(
    session_factory: sessionmaker[Session],
    email_provider: EmailProvider,
    *,
    min_poll_seconds: float = 2.0,
    max_poll_seconds: float = 60.0,
    max_attempts: int = 5,
    stop_event: threading.Event | None = None,
    simulator_enabled: bool = False,
    transfer_provider: Any | None = None,
    account_provider: Any | None = None,
    reconcile_interval_seconds: float = DEFAULT_RECONCILIATION_INTERVAL_SECONDS,
    job_lease_seconds: float = DEFAULT_JOB_LEASE_SECONDS,
) -> None:
    """Run the jobs worker loop with exponential idle backoff (AD-8) and reconciliation."""
    from paysplit.modules.reconciliation.service import reconcile

    poll_interval = min_poll_seconds
    next_reconciliation = time.monotonic()
    while stop_event is None or not stop_event.is_set():
        if time.monotonic() >= next_reconciliation:
            next_reconciliation = time.monotonic() + reconcile_interval_seconds
            reconcile(session_factory, lease_seconds=job_lease_seconds, max_attempts=max_attempts)
        try:
            count = run_once(
                session_factory,
                email_provider,
                max_attempts=max_attempts,
                simulator_enabled=simulator_enabled,
                transfer_provider=transfer_provider,
                account_provider=account_provider,
            )
            if count > 0:
                poll_interval = min_poll_seconds
            else:
                poll_interval = min(max_poll_seconds, poll_interval * 2.0)
        except Exception as exc:
            logger.exception("Worker loop error: %s", type(exc).__name__)
            poll_interval = min(max_poll_seconds, poll_interval * 2.0)
        if stop_event is not None:
            stop_event.wait(poll_interval)
        else:
            time.sleep(poll_interval)


def build_transfer_provider(settings: Any) -> Any:
    """Payout adapter for the configured funding mode (simulator, or Paystack test/live keys)."""
    if settings.PAYOUT_FUNDING_MODE == "simulator":
        from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter

        return SimulatedPaymentAdapter()
    from paysplit.adapters.payment.paystack import (
        MockTransferPaystackAdapter,
        PaystackPaymentAdapter,
    )

    adapter_class = PaystackPaymentAdapter
    if settings.PAYSTACK_MOCK_TRANSFERS:
        logger.warning("PAYSTACK_MOCK_TRANSFERS is on: no payout reaches a bank account")
        adapter_class = MockTransferPaystackAdapter
    return adapter_class(
        secret_key=settings.PAYSTACK_SECRET_KEY,
        webhook_secret=settings.PAYSTACK_WEBHOOK_SECRET,
        base_url=settings.PAYSTACK_BASE_URL,
        timeout_seconds=settings.PAYSTACK_TIMEOUT_SECONDS,
        app_env=settings.APP_ENV,
    )


def build_account_provider(settings: Any) -> Any:
    """Adapter for salary accounts, pay-ins and bank lookups, shared by the API and worker."""
    if settings.payment_simulator_enabled:
        from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter

        return SimulatedPaymentAdapter()
    from paysplit.adapters.payment.paystack import PaystackPaymentAdapter

    return PaystackPaymentAdapter(
        secret_key=settings.PAYSTACK_SECRET_KEY,
        webhook_secret=settings.PAYSTACK_WEBHOOK_SECRET,
        base_url=settings.PAYSTACK_BASE_URL,
        timeout_seconds=settings.PAYSTACK_TIMEOUT_SECONDS,
        preferred_bank=settings.PAYSTACK_DVA_PREFERRED_BANK,
        app_env=settings.APP_ENV,
        # Sandbox only: test keys have a tiny daily quota for live account lookups.
        resolve_accounts_locally=(
            settings.APP_ENV != "production" and settings.PAYSTACK_SECRET_KEY.startswith("sk_test_")
        ),
    )


def main() -> None:
    """Standalone CLI entrypoint (`python -m paysplit.worker`)."""
    from paysplit.adapters.email.brevo import BrevoEmailProvider
    from paysplit.common.config import get_settings
    from paysplit.common.db import create_db_engine, create_session_factory
    from paysplit.common.logging import configure_logging
    from paysplit.common.monitoring import configure_sentry

    settings = get_settings()
    configure_logging("DEBUG" if settings.DEBUG else "INFO")
    configure_sentry(settings)
    engine = create_db_engine(settings.DATABASE_URL)
    session_factory = create_session_factory(engine)
    provider = BrevoEmailProvider(
        api_key=settings.BREVO_API_KEY,
        default_from=settings.EMAIL_FROM,
    )
    try:
        run_forever(
            session_factory,
            provider,
            min_poll_seconds=settings.WORKER_POLL_MIN_SECONDS,
            max_poll_seconds=settings.WORKER_POLL_MAX_SECONDS,
            max_attempts=settings.WORKER_MAX_ATTEMPTS,
            simulator_enabled=settings.test_pay_in_provider is not None,
            transfer_provider=build_transfer_provider(settings),
            account_provider=build_account_provider(settings),
            reconcile_interval_seconds=settings.RECONCILIATION_INTERVAL_SECONDS,
            job_lease_seconds=settings.WORKER_JOB_LEASE_SECONDS,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
