"""The one place that reacts to money events.

Call these inside the transaction that records the event, so the in-app notification and the
email job commit or roll back with it (AD-4). Their unique keys name the event, not the delivery.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import MOCK_TRANSFER_ID_PREFIX
from paysplit.core.money import Money
from paysplit.modules.auth.models import User
from paysplit.modules.notifications import email_templates
from paysplit.modules.notifications.models import Notification
from paysplit.worker import JOB_TYPE_SEND_EMAIL, enqueue_job

if TYPE_CHECKING:
    from paysplit.modules.salary.models import SalaryPayment
    from paysplit.modules.splits.models import (
        BeneficiaryTransfer,
        SplitExecution,
        SplitExecutionItem,
    )


def _enqueue_email(
    session: Session,
    *,
    user: User,
    template: str,
    idempotency_key: str,
    content: tuple[str, str, str],
) -> None:
    subject, html_body, text_body = content
    enqueue_job(
        session,
        job_type=JOB_TYPE_SEND_EMAIL,
        idempotency_key=idempotency_key,
        payload={
            "user_id": str(user.id),
            "template": template,
            "to": user.email,
            "subject": subject,
            "html": html_body,
            "text": text_body,
        },
    )


def _notify(
    session: Session,
    *,
    user: User,
    type_: str,
    event_key: str,
    amount_kobo: int,
    currency: str,
    transaction_id: str,
) -> None:
    session.add(
        Notification(
            user_id=user.id,
            type=type_,
            event_key=event_key,
            amount_kobo=amount_kobo,
            currency=currency,
            transaction_id=transaction_id,
        )
    )


def _recipient_name(item: SplitExecutionItem) -> str:
    return (item.destination_snapshot or {}).get("name") or "your beneficiary"


def salary_received(session: Session, *, payment: SalaryPayment) -> None:
    """A confirmed salary payment was credited to its owner's salary account."""
    user = session.get(User, payment.user_id)
    if user is None:
        return
    _notify(
        session,
        user=user,
        type_="salary_received",
        event_key=f"salary_received:{payment.id}",
        amount_kobo=payment.amount_kobo,
        currency=payment.currency,
        transaction_id=f"salary-{payment.id}",
    )
    _enqueue_email(
        session,
        user=user,
        template="salary_received",
        idempotency_key=f"salary_received:{payment.id}",
        content=email_templates.render_salary_received(
            first_name=user.first_name,
            amount=Money(payment.amount_kobo, payment.currency),
            paid_at=payment.paid_at,
        ),
    )


def split_rules_skipped(session: Session, *, user: User, execution: SplitExecution) -> None:
    """Tell the owner when a new split run left a rule unpaid. Does nothing otherwise."""
    from paysplit.modules.splits.models import SplitExecutionItem

    session.flush()
    items = list(
        session.scalars(
            select(SplitExecutionItem)
            .where(SplitExecutionItem.execution_id == execution.id)
            .order_by(SplitExecutionItem.ordinal)
        )
    )
    # A rule that works out to zero had nothing to pay, so it is not worth reporting.
    unpaid = sum(item.requested_kobo for item in items if item.status == "skipped")
    if not unpaid:
        return
    paid = next((item for item in items if item.allocated_kobo), None)
    if paid is None:
        # Nothing was paid: report the money that is still in the salary account.
        type_, amount = "split_skipped", execution.remaining_kobo
    else:
        type_, amount = "split_partial", unpaid
    if execution.salary_payment_id is not None:
        transaction_id = f"salary-{execution.salary_payment_id}"
    else:
        # A balance run is only recorded when it pays something, and has no salary to link to.
        assert paid is not None
        kind = "allocation" if paid.destination_type == "wallet" else "transfer"
        transaction_id = f"{kind}-{paid.id}"
    _notify(
        session,
        user=user,
        type_=type_,
        event_key=f"{type_}:{execution.id}",
        amount_kobo=amount,
        currency=execution.currency,
        transaction_id=transaction_id,
    )


def payout_succeeded(
    session: Session, *, transfer: BeneficiaryTransfer, item: SplitExecutionItem
) -> None:
    """A beneficiary transfer was confirmed successful."""
    user = session.get(User, transfer.user_id)
    if user is None:
        return
    _notify(
        session,
        user=user,
        type_="payout_succeeded",
        event_key=f"payout_succeeded:{transfer.id}",
        amount_kobo=transfer.amount_kobo,
        currency=transfer.currency,
        transaction_id=f"transfer-{item.id}",
    )
    _enqueue_email(
        session,
        user=user,
        template="payout_receipt",
        idempotency_key=f"payout_receipt:{transfer.id}",
        content=email_templates.render_payout_receipt(
            first_name=user.first_name,
            amount=Money(transfer.amount_kobo, transfer.currency),
            recipient_name=_recipient_name(item),
            reference=transfer.reference,
            paid_at=transfer.succeeded_at or datetime.now(UTC),
            test_mode=(transfer.provider_transfer_id or "").startswith(MOCK_TRANSFER_ID_PREFIX),
        ),
    )


def payout_failed(
    session: Session, *, transfer: BeneficiaryTransfer, item: SplitExecutionItem
) -> None:
    """A transfer ended failed or reversed and its money returned to the salary balance."""
    user = session.get(User, transfer.user_id)
    if user is None:
        return
    reversed_ = transfer.status == "reversed"
    _notify(
        session,
        user=user,
        type_="payout_reversed" if reversed_ else "payout_failed",
        event_key=f"payout_failed:{transfer.id}",
        amount_kobo=transfer.amount_kobo,
        currency=transfer.currency,
        transaction_id=f"transfer-{item.id}",
    )
    _enqueue_email(
        session,
        user=user,
        template="payout_failed",
        idempotency_key=f"payout_failed:{transfer.id}",
        content=email_templates.render_payout_failed(
            first_name=user.first_name,
            amount=Money(transfer.amount_kobo, transfer.currency),
            recipient_name=_recipient_name(item),
            reference=transfer.reference,
            reversed_=reversed_,
        ),
    )
