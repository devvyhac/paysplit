"""Notification preferences: only the monthly summary can be turned off (FR-24)."""

from __future__ import annotations

from sqlalchemy import select
from tests.integration.test_mock_transfers import _run_with_beneficiary
from tests.integration.test_money_event_emails import _Outbox, _work
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import split_api  # noqa: F401

from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.worker import Job

URL = "/api/v1/notifications/preferences"
MANDATORY = ["security", "verification", "money_movement"]


def _body(enabled: bool) -> dict:
    return {"optional": {"monthly_split_summary": enabled}, "mandatory": MANDATORY}


def test_default_on_update_persists_and_is_owner_only(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, settings = split_api
    assert client.get(URL, headers=headers).json() == _body(True)

    for _ in range(2):
        response = client.put(URL, json={"monthly_split_summary": False}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json() == _body(False)
    assert client.get(URL, headers=headers).json() == _body(False)
    export = client.get("/api/v1/me/export", headers=headers).json()
    assert export["profile"]["monthly_split_summary_enabled"] is False

    other = _create_user(pg_session_factory, email="other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)
    assert client.get(URL, headers=other_headers).json() == _body(True)

    with pg_session_factory() as session:
        audits = session.scalars(
            select(AuditLog).where(AuditLog.action == "user.notification_preferences_updated")
        ).all()
        assert [a.actor_user_id for a in audits] == [user.id]


def test_rejects_mandatory_categories_and_unauthorised_callers(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, settings = split_api
    for payload in (
        {},
        {"monthly_split_summary": None},
        {"monthly_split_summary": "false"},
        {"monthly_split_summary": False, "security": False},
        {"money_movement": False},
    ):
        assert client.put(URL, json=payload, headers=headers).status_code == 422, payload
    assert client.get(URL, headers=headers).json() == _body(True)

    assert client.get(URL).status_code == 401
    assert client.put(URL, json={"monthly_split_summary": False}).status_code == 401
    unverified = _create_user(pg_session_factory, email="new@example.test")
    with pg_session_factory() as session:
        session.get(User, unverified.id).email_verified_at = None
        session.commit()
    response = client.get(URL, headers=_auth_headers(unverified, settings.JWT_SECRET))
    assert response.status_code == 403


def test_money_emails_still_go_out_with_the_summary_off(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    off = {"monthly_split_summary": False}
    assert client.put(URL, json=off, headers=headers).status_code == 200

    _run_with_beneficiary(split_api, pg_session_factory, "prefs")
    _work(pg_session_factory, _Outbox(), SimulatedPaymentAdapter())

    with pg_session_factory() as session:
        templates = {
            job.payload["template"]
            for job in session.scalars(select(Job).where(Job.job_type == "send_email"))
        }
    assert {"salary_received", "payout_receipt"} <= templates
