"""The one place that reacts to money events.

Call these inside the transaction that records the event, so the notification commits or
rolls back with it (AD-4). Each job's idempotency key names the event, not the delivery.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import MOCK_TRANSFER_ID_PREFIX
from paysplit.core.money import Money
from paysplit.modules.auth.models import User
from paysplit.modules.notifications import email_templates
from paysplit.worker import JOB_TYPE_SEND_EMAIL, enqueue_job

if TYPE_CHECKING:
    from paysplit.modules.salary.models import SalaryPayment
    from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecutionItem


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


def _recipient_name(item: SplitExecutionItem) -> str:
    return (item.destination_snapshot or {}).get("name") or "your beneficiary"


def salary_received(session: Session, *, payment: SalaryPayment) -> None:
    """A confirmed salary payment was credited to its owner's salary account."""
    user = session.get(User, payment.user_id)
    if user is None:
        return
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


def payout_succeeded(
    session: Session, *, transfer: BeneficiaryTransfer, item: SplitExecutionItem
) -> None:
    """A beneficiary transfer was confirmed successful."""
    user = session.get(User, transfer.user_id)
    if user is None:
        return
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
            reversed_=transfer.status == "reversed",
        ),
    )
