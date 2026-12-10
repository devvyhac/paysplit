"""Salary pay-ins: ingestion (E02-REQ-07) and the owner's read views."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import PayInWebhookEvent
from paysplit.common.errors import NotFoundError
from paysplit.common.logging import scrub_value
from paysplit.common.security import mask_identifier
from paysplit.core.ledger_rules import AccountType, plan_salary_pay_in
from paysplit.core.money import Money
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import CLOSED_STATUS, User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.notifications import money_events
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import SplitExecution, SplitExecutionPayment
from paysplit.worker import JOB_TYPE_EXECUTE_SPLIT, enqueue_job


def process_pay_in_webhook(
    session: Session,
    *,
    event: PayInWebhookEvent,
) -> str:
    """Process a verified payment webhook event inside the caller's DB transaction.

    Returns one of: 'ignored', 'duplicate', 'unmatched', 'credited'.
    """
    if not event.is_confirmed_pay_in:
        return "ignored"

    existing = session.scalars(
        select(SalaryPayment).where(SalaryPayment.provider_reference == event.provider_reference)
    ).first()
    if existing is not None:
        return "duplicate"

    accounts = select(CollectionAccount).where(
        CollectionAccount.provider == event.provider,
        CollectionAccount.status == "active",
        CollectionAccount.currency == event.currency,
    )
    if event.account_reference:
        try:
            account_id = UUID(hex=event.account_reference.removeprefix("paysplit-salary-"))
        except ValueError:
            return "ignored"
        if event.account_reference != f"paysplit-salary-{account_id.hex}":
            return "ignored"
        accounts = accounts.where(CollectionAccount.id == account_id)
    elif event.account_number:
        accounts = accounts.where(CollectionAccount.account_number == event.account_number)
    else:
        return "ignored"
    collection_account = session.scalars(accounts).first()

    safe_meta = scrub_value(event.raw_metadata)
    raw_metadata = safe_meta if isinstance(safe_meta, dict) else {}

    if collection_account is None:
        payment = SalaryPayment(
            user_id=None,
            collection_account_id=None,
            ledger_transaction_id=None,
            provider=event.provider,
            provider_reference=event.provider_reference,
            account_number=event.account_number,
            amount_kobo=event.amount_kobo,
            currency=event.currency,
            status="unmatched",
            paid_at=event.paid_at,
            raw_metadata=raw_metadata,
        )
        try:
            with session.begin_nested():
                session.add(payment)
                session.flush()
        except IntegrityError:
            return "duplicate"

        audit_service.record(
            session,
            action="salary.pay_in_unmatched",
            actor_role="system",
            target_type="salary_payment",
            target_id=str(payment.id),
            metadata={
                "provider": event.provider,
                "provider_reference": event.provider_reference,
                "amount_kobo": event.amount_kobo,
                "currency": event.currency,
            },
        )
        return "unmatched"

    # Closing an account holds this lock, so the pay-in lands wholly before or after it.
    owner_status = session.scalar(
        select(User.status).where(User.id == collection_account.user_id).with_for_update()
    )

    payment = SalaryPayment(
        user_id=collection_account.user_id,
        collection_account_id=collection_account.id,
        ledger_transaction_id=None,
        provider=event.provider,
        provider_reference=event.provider_reference,
        account_number=collection_account.account_number,
        amount_kobo=event.amount_kobo,
        currency=event.currency,
        status="credited",
        funding_provenance=(
            "simulated"
            if event.provider == "simulator"
            or (
                event.provider == "paystack"
                and event.provider_reference.startswith("paystack:sim_")
            )
            else "provider_verified"
        ),
        paid_at=event.paid_at,
        raw_metadata=raw_metadata,
    )
    try:
        with session.begin_nested():
            session.add(payment)
            session.flush()
    except IntegrityError:
        return "duplicate"

    external_account = ledger_service.get_or_create_system_account(
        session,
        AccountType.EXTERNAL,
        currency=event.currency,
    )
    plan = plan_salary_pay_in(
        external_account_id=external_account.id,
        salary_account_id=collection_account.ledger_account_id,
        amount=Money(event.amount_kobo, event.currency),
        provider_reference=event.provider_reference,
    )
    ledger_tx = ledger_service.post_plan(
        session,
        plan,
        metadata={
            "provider": event.provider,
            "collection_account_id": str(collection_account.id),
            "salary_payment_id": str(payment.id),
        },
    )
    payment.ledger_transaction_id = ledger_tx.id
    session.flush()

    # Money sent to a closed account is held for its owner, never split.
    if owner_status != CLOSED_STATUS:
        enqueue_job(
            session,
            job_type=JOB_TYPE_EXECUTE_SPLIT,
            idempotency_key=f"split:{payment.id}",
            payload={
                "salary_payment_id": str(payment.id),
                "user_id": str(collection_account.user_id),
                "amount_kobo": event.amount_kobo,
                "currency": event.currency,
            },
        )
    money_events.salary_received(session, payment=payment)
    audit_service.record(
        session,
        action="salary.pay_in_credited",
        actor_user_id=collection_account.user_id,
        actor_role="system",
        target_type="salary_payment",
        target_id=str(payment.id),
        metadata={
            "provider": event.provider,
            "provider_reference": event.provider_reference,
            "amount_kobo": event.amount_kobo,
            "currency": event.currency,
            "ledger_transaction_id": str(ledger_tx.id),
        },
    )
    return "credited"


def executions_by_payment(session: Session, payment_ids: list[UUID]) -> dict[UUID, Any]:
    """The run that consumed each payment, for runs of one payment or of several."""
    direct = select(
        SplitExecution.salary_payment_id, SplitExecution.id, SplitExecution.status
    ).where(SplitExecution.salary_payment_id.in_(payment_ids))
    combined = (
        select(SplitExecutionPayment.salary_payment_id, SplitExecution.id, SplitExecution.status)
        .join(SplitExecution, SplitExecution.id == SplitExecutionPayment.execution_id)
        .where(SplitExecutionPayment.salary_payment_id.in_(payment_ids))
    )
    # Only balance runs have no payment, and the filters above never match them.
    return {row.salary_payment_id: row for row in session.execute(direct.union(combined))}


def _owner_views(session: Session, payments: list[SalaryPayment]) -> list[dict[str, Any]]:
    executions = executions_by_payment(session, [p.id for p in payments])
    views = []
    for payment in payments:
        execution = executions.get(payment.id)
        views.append(
            {
                "id": payment.id,
                "amount_kobo": payment.amount_kobo,
                "currency": payment.currency,
                "status": payment.status,
                "funding_provenance": payment.funding_provenance,
                "provider_reference": payment.provider_reference,
                "account_number_masked": mask_identifier(payment.account_number),
                "split_execution_id": execution.id if execution else None,
                "split_status": execution.status if execution else None,
                "transaction_id": f"salary-{payment.id}",
                "paid_at": payment.paid_at,
                "created_at": payment.created_at,
            }
        )
    return views


def list_owned_payments(
    session: Session, *, owner_id: UUID, limit: int, offset: int
) -> dict[str, Any]:
    """The owner's salary payments, most recently paid first."""
    # Unmatched pay-ins have no owner, so this never returns one.
    owned = SalaryPayment.user_id == owner_id
    total = session.scalar(select(func.count()).select_from(SalaryPayment).where(owned))
    payments = session.scalars(
        select(SalaryPayment)
        .where(owned)
        .order_by(SalaryPayment.paid_at.desc(), SalaryPayment.id)
        .limit(limit)
        .offset(offset)
    )
    return {
        "total": total or 0,
        "limit": limit,
        "offset": offset,
        "items": _owner_views(session, list(payments)),
    }


def get_owned_payment(session: Session, *, owner_id: UUID, payment_id: UUID) -> dict[str, Any]:
    """One of the owner's salary payments; other users' ids return 404."""
    payment = session.get(SalaryPayment, payment_id)
    if payment is None or payment.user_id != owner_id:
        raise NotFoundError(code="SALARY_PAYMENT_NOT_FOUND", message="Salary payment not found.")
    return _owner_views(session, [payment])[0]
