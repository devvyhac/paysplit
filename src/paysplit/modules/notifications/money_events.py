"""The one place that reacts to money and verification events.

Call these inside the transaction that records the event, so the in-app notification and the
email job commit or roll back with it (AD-4). Their unique keys name the event, not the delivery.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import MOCK_TRANSFER_ID_PREFIX
from paysplit.common.logging import get_logger
from paysplit.core.kyc_types import KycStatus
from paysplit.core.money import Money
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import CLOSED_STATUS, User
from paysplit.modules.notifications import email_templates
from paysplit.modules.notifications.models import Notification
from paysplit.worker import (
    JOB_TYPE_KYC_NOTIFICATION,
    JOB_TYPE_PROVISION_ACCOUNT,
    JOB_TYPE_SEND_EMAIL,
    enqueue_job,
)

if TYPE_CHECKING:
    from paysplit.modules.kyc.models import KycVerification
    from paysplit.modules.salary.models import SalaryPayment
    from paysplit.modules.splits.models import (
        BeneficiaryTransfer,
        SplitExecution,
        SplitExecutionItem,
    )

logger = get_logger(__name__)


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


def _run_items(session: Session, execution: SplitExecution) -> list[SplitExecutionItem]:
    from paysplit.modules.splits.models import SplitExecutionItem

    session.flush()  # sessions run with autoflush=False
    return list(
        session.scalars(
            select(SplitExecutionItem)
            .where(SplitExecutionItem.execution_id == execution.id)
            .order_by(SplitExecutionItem.ordinal)
        )
    )


def _run_transaction_id(execution: SplitExecution, paid: SplitExecutionItem | None) -> str:
    if execution.salary_payment_id is not None:
        return f"salary-{execution.salary_payment_id}"
    # A balance run is only recorded when it pays something, and has no salary to link to.
    assert paid is not None
    kind = "allocation" if paid.destination_type == "wallet" else "transfer"
    return f"{kind}-{paid.id}"


def _already_notified(session: Session, event_key: str) -> bool:
    return (
        session.scalar(select(Notification.id).where(Notification.event_key == event_key))
        is not None
    )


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
    if user.status == CLOSED_STATUS:
        funds_held_after_closure(
            session,
            user=user,
            amount=Money(payment.amount_kobo, payment.currency),
            event_key=f"salary:{payment.id}",
            target_type="salary_payment",
            target_id=str(payment.id),
        )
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


def account_closed(session: Session, *, user: User, closed_at: datetime) -> None:
    """The security notice for a closure."""
    _enqueue_email(
        session,
        user=user,
        template="account_closed",
        idempotency_key=f"account_closed:{user.id}:{closed_at.isoformat()}",
        content=email_templates.render_account_closed(
            first_name=user.first_name, closed_at=closed_at
        ),
    )


def funds_held_after_closure(
    session: Session,
    *,
    user: User,
    amount: Money,
    event_key: str,
    target_type: str,
    target_id: str,
) -> None:
    """Money reached the salary balance of a closed account: tell its owner and operators."""
    logger.error(
        "Funds received for closed account %s: %s kobo held (%s %s), return them manually",
        user.id,
        amount.amount_kobo,
        target_type,
        target_id,
    )
    audit_service.record(
        session,
        action="account.funds_received_after_closure",
        actor_user_id=user.id,
        actor_role="system",
        target_type=target_type,
        target_id=target_id,
        metadata={"amount_kobo": amount.amount_kobo, "currency": amount.currency},
    )
    _enqueue_email(
        session,
        user=user,
        template="closed_account_funds",
        idempotency_key=f"closed_account_funds:{event_key}",
        content=email_templates.render_closed_account_funds(
            first_name=user.first_name, amount=amount
        ),
    )


def split_rules_skipped(session: Session, *, user: User, execution: SplitExecution) -> None:
    """Tell the owner when a new split run left a rule unpaid. Does nothing otherwise."""
    items = _run_items(session, execution)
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
    _notify(
        session,
        user=user,
        type_=type_,
        event_key=f"{type_}:{execution.id}",
        amount_kobo=amount,
        currency=execution.currency,
        transaction_id=_run_transaction_id(execution, paid),
    )


def split_completed(session: Session, *, user: User, execution: SplitExecution) -> None:
    """Tell the owner once every rule of a run that had something to pay has been paid.

    Call whenever a run's items may have settled. A run with an unpaid rule never qualifies:
    `split_rules_skipped` or the failed payout already reported it.
    """
    items = _run_items(session, execution)
    paid = [item for item in items if item.status == "success"]
    unpaid = any(
        item.status != "success" and not (item.status == "skipped" and not item.requested_kobo)
        for item in items
    )
    event_key = f"split_completed:{execution.id}"
    # A reversed payout that is retried and succeeds completes the same run a second time.
    if not paid or unpaid or _already_notified(session, event_key):
        return
    _notify(
        session,
        user=user,
        type_="split_completed",
        event_key=event_key,
        amount_kobo=sum(item.allocated_kobo for item in paid),
        currency=execution.currency,
        transaction_id=_run_transaction_id(execution, paid[0]),
    )


_KYC_RESULTS = frozenset(
    {KycStatus.APPROVED, KycStatus.REJECTED, KycStatus.REVERIFICATION_REQUIRED}
)


def kyc_result(session: Session, *, ver: KycVerification, previous_status: str | None) -> None:
    """Email and notify the owner when a verification newly reaches a result.

    An approval also queues the owner's salary account.
    """
    status = ver.overall_status
    if status == previous_status or status not in _KYC_RESULTS:
        return
    event_key = f"kyc_{status}:{ver.id}"
    user = session.get(User, ver.user_id)
    if user is None or _already_notified(session, event_key):
        return
    session.add(Notification(user_id=user.id, type=f"kyc_{status}", event_key=event_key))
    enqueue_job(
        session,
        job_type=JOB_TYPE_KYC_NOTIFICATION,
        idempotency_key=f"kyc_notify:{ver.id}:{status}",
        payload={
            "user_id": str(user.id),
            "verification_id": str(ver.id),
            "overall_status": status,
        },
    )
    if status == KycStatus.APPROVED:
        enqueue_job(
            session,
            job_type=JOB_TYPE_PROVISION_ACCOUNT,
            idempotency_key=f"provision_account:{ver.id}",
            payload={"user_id": str(user.id)},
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
        transaction_id=f"transfer-{transfer.id}",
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
        transaction_id=f"transfer-{transfer.id}",
    )
    if user.status == CLOSED_STATUS:
        # Only a reversal after success can get here: closure waits for pending payouts.
        funds_held_after_closure(
            session,
            user=user,
            amount=Money(transfer.amount_kobo, transfer.currency),
            event_key=f"transfer:{transfer.id}",
            target_type="beneficiary_transfer",
            target_id=str(transfer.id),
        )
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
            reversed_=reversed_,
        ),
    )
