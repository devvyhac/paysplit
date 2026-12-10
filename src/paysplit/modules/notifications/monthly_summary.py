"""Monthly split summary email (FR-24): once per user per month, through the outbox.

Months are calendar months in Africa/Lagos. The first sweep after a month ends decides who gets
its summary and records the month in `audit_logs`, so that month is never looked at again. The
first sweep a database ever sees records the month just ended without sending it: deploying
this does not email old summaries. A month missed while no worker ran is only made up if it is
still the month just ended.
"""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import MOCK_TRANSFER_ID_PREFIX
from paysplit.core.money import Money
from paysplit.modules.audit import service as audit_service
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.notifications import email_templates
from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecution, SplitExecutionItem
from paysplit.worker import JOB_TYPE_SEND_EMAIL, enqueue_job

TEMPLATE = "monthly_split_summary"
_MONTH_ACTION = "monthly_split_summary.month_closed"
_LAGOS = ZoneInfo("Africa/Lagos")


def _previous_month(now: datetime) -> tuple[datetime, datetime]:
    """Start and end of the calendar month before the one `now` falls in."""
    today = now.astimezone(_LAGOS).date()
    end = today.replace(day=1)
    start = (end - timedelta(days=1)).replace(day=1)
    return datetime.combine(start, time.min, _LAGOS), datetime.combine(end, time.min, _LAGOS)


def queue_monthly_summaries(session: Session, *, now: datetime) -> list[uuid.UUID]:
    """Queue last month's summaries if that month is still open. Returns the users emailed.

    The caller commits, and must keep two sweeps from running at once.
    """
    start, end = _previous_month(now)
    month = f"{start:%Y-%m}"
    closed = select(AuditLog.id).where(AuditLog.action == _MONTH_ACTION)
    if session.scalar(closed.where(AuditLog.target_id == month).limit(1)) is not None:
        return []
    first_sweep = session.scalar(closed.limit(1)) is None
    queued = [] if first_sweep else _queue_month(session, start=start, end=end)
    audit_service.record(
        session,
        action=_MONTH_ACTION,
        actor_role="system",
        target_type="month",
        target_id=month,
        metadata={"queued": len(queued), "first_sweep": first_sweep},
    )
    return queued


def _queue_month(session: Session, *, start: datetime, end: datetime) -> list[uuid.UUID]:
    """One email job per opted-in user whose split runs of the month moved or reserved money."""
    in_month = (SplitExecution.started_at >= start, SplitExecution.started_at < end)
    rows = session.execute(
        select(
            SplitExecution.user_id,
            SplitExecutionItem.destination_type,
            SplitExecutionItem.status,
            func.sum(SplitExecutionItem.allocated_kobo),
        )
        .join(SplitExecution, SplitExecution.id == SplitExecutionItem.execution_id)
        .join(User, User.id == SplitExecution.user_id)
        .where(
            *in_month,
            SplitExecutionItem.allocated_kobo > 0,
            SplitExecutionItem.status != "skipped",
            User.monthly_split_summary_enabled.is_(True),
            User.status == "active",
            User.email_verified_at.is_not(None),
        )
        .group_by(
            SplitExecution.user_id,
            SplitExecutionItem.destination_type,
            SplitExecutionItem.status,
        )
    )
    totals: dict[uuid.UUID, dict[str, int]] = {}
    for user_id, destination, status, amount in rows:
        if status in ("failed", "reversed"):
            bucket = "returned"
        elif status == "pending":
            bucket = "pending"
        else:
            bucket = "wallets" if destination == "wallet" else "paid"
        user_totals = totals.setdefault(user_id, {})
        user_totals[bucket] = user_totals.get(bucket, 0) + int(amount)
    if not totals:
        return []

    mocked = set(
        session.scalars(
            select(SplitExecution.user_id)
            .join(SplitExecutionItem, SplitExecutionItem.execution_id == SplitExecution.id)
            .join(
                BeneficiaryTransfer,
                BeneficiaryTransfer.execution_item_id == SplitExecutionItem.id,
            )
            .where(
                *in_month,
                BeneficiaryTransfer.status == "success",
                BeneficiaryTransfer.provider_transfer_id.startswith(
                    MOCK_TRANSFER_ID_PREFIX, autoescape=True
                ),
            )
        )
    )
    users = session.scalars(select(User).where(User.id.in_(totals)).order_by(User.id))
    queued = []
    for user in users:
        amounts = {bucket: Money(kobo, "NGN") for bucket, kobo in totals[user.id].items()}
        subject, html_body, text_body = email_templates.render_monthly_split_summary(
            first_name=user.first_name,
            month=start,
            wallets=amounts.get("wallets"),
            paid=amounts.get("paid"),
            pending=amounts.get("pending"),
            returned=amounts.get("returned"),
            test_mode=user.id in mocked,
        )
        enqueue_job(
            session,
            job_type=JOB_TYPE_SEND_EMAIL,
            idempotency_key=f"{TEMPLATE}:{user.id}:{start:%Y-%m}",
            payload={
                "user_id": str(user.id),
                "template": TEMPLATE,
                "to": user.email,
                "subject": subject,
                "html": html_body,
                "text": text_body,
            },
        )
        queued.append(user.id)
    return queued
