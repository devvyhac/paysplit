"""Salary pay-in processing, ledger crediting, and execute_split outbox enqueueing (E02-REQ-07)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import PayInWebhookEvent
from paysplit.common.logging import scrub_value
from paysplit.core.ledger_rules import AccountType, plan_salary_pay_in
from paysplit.core.money import Money
from paysplit.modules.audit import service as audit_service
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.notifications import money_events
from paysplit.modules.salary.models import SalaryPayment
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
