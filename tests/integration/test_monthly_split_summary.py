"""One monthly split summary per opted-in user, and none for old months on deploy (FR-24)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select, update
from tests.integration.test_mock_transfers import _run_with_beneficiary
from tests.integration.test_money_event_emails import _Outbox, _work
from tests.integration.test_split_execution import split_api  # noqa: F401

from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.notifications.monthly_summary import queue_monthly_summaries
from paysplit.modules.reconciliation.service import reconcile
from paysplit.modules.splits.models import SplitExecution
from paysplit.worker import Job

PREFIX = "Your split summary"


def _at(year: int, month: int, day: int, hour: int = 12) -> datetime:
    return datetime(year, month, day, hour, tzinfo=UTC)


def _sweep(factory, now: datetime) -> list:
    with factory() as session:
        queued = queue_monthly_summaries(session, now=now)
        session.commit()
        return queued


def _split_on(split_api, factory, moment: datetime) -> None:  # noqa: F811
    _run_with_beneficiary(split_api, factory, "summary")
    with factory() as session:
        session.execute(update(SplitExecution).values(started_at=moment))
        session.commit()


def _summary_jobs(factory) -> list[Job]:
    with factory() as session:
        jobs = session.scalars(select(Job).where(Job.job_type == "send_email"))
        return [j for j in jobs if j.payload["template"] == "monthly_split_summary"]


def test_first_sweep_sends_nothing_then_each_month_once(
    split_api,  # noqa: F811
    pg_session_factory,
):
    user = split_api[1]
    # Splits from before the deployment.
    _split_on(split_api, pg_session_factory, _at(2026, 11, 20))
    assert _sweep(pg_session_factory, _at(2026, 12, 10)) == []
    assert _sweep(pg_session_factory, _at(2026, 12, 31)) == []
    assert _summary_jobs(pg_session_factory) == []

    # 23:30 UTC on 31 December is already January in Lagos.
    with pg_session_factory() as session:
        session.execute(update(SplitExecution).values(started_at=_at(2026, 12, 31, 22)))
        session.commit()
    assert _sweep(pg_session_factory, _at(2026, 12, 31, 23)) == [user.id]
    assert _sweep(pg_session_factory, _at(2027, 1, 1)) == []

    (job,) = _summary_jobs(pg_session_factory)
    assert job.idempotency_key == f"monthly_split_summary:{user.id}:2026-12"
    outbox = _Outbox()
    _work(pg_session_factory, outbox, SimulatedPaymentAdapter())
    (message,) = [m for m in outbox.sent if m.subject.startswith(PREFIX)]
    assert message.subject == "Your split summary for December 2026"
    assert message.to == user.email
    assert "Moved to your wallets: NGN 250.00" in message.text
    # The payout had not been dispatched when the month was summarised.
    assert "Payouts still processing: NGN 200.00" in message.text
    assert "Paid to your beneficiaries" not in message.text
    assert "0123456789" not in message.text + message.html

    # January had no splits, so it is closed without an email.
    assert _sweep(pg_session_factory, _at(2027, 2, 1)) == []
    assert len(_summary_jobs(pg_session_factory)) == 1


def test_a_month_missed_by_a_stopped_worker_is_not_sent_late(
    split_api,  # noqa: F811
    pg_session_factory,
):
    _sweep(pg_session_factory, _at(2026, 10, 1))
    _split_on(split_api, pg_session_factory, _at(2026, 10, 15))
    assert _sweep(pg_session_factory, _at(2026, 12, 2)) == []


def test_opted_out_or_inactive_users_get_nothing_even_if_they_opt_back_in(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    _sweep(pg_session_factory, _at(2026, 11, 1))
    _split_on(split_api, pg_session_factory, _at(2026, 11, 15))

    def sweep_with(**values) -> list:
        with pg_session_factory() as session:
            session.execute(update(User).where(User.id == user.id).values(**values))
            queued = queue_monthly_summaries(session, now=_at(2026, 12, 1))
            session.rollback()
            return queued

    assert sweep_with(status="suspended") == []
    assert sweep_with(email_verified_at=None) == []
    assert sweep_with(status="active") == [user.id]

    url = "/api/v1/notifications/preferences"
    off = client.put(url, json={"monthly_split_summary": False}, headers=headers)
    assert off.status_code == 200, off.text
    assert _sweep(pg_session_factory, _at(2026, 12, 1)) == []
    client.put(url, json={"monthly_split_summary": True}, headers=headers)
    assert _sweep(pg_session_factory, _at(2026, 12, 2)) == []
    assert _summary_jobs(pg_session_factory) == []


def test_reconciliation_runs_the_sweep(split_api, pg_session_factory):  # noqa: F811
    assert reconcile(pg_session_factory).summary_user_ids == []
    with pg_session_factory() as session:
        closed = session.scalars(
            select(AuditLog).where(AuditLog.action == "monthly_split_summary.month_closed")
        ).all()
        assert [row.metadata_json["first_sweep"] for row in closed] == [True]
