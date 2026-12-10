"""Account closure (FR-25): what blocks it, what it ends, and money that arrives afterwards."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, update
from tests.integration.test_salary_collection import _auth_headers, _create_user, _StubEmailProvider
from tests.integration.test_split_execution import (  # noqa: F401
    _prepare,
    _salary,
    split_api,
)

from paysplit.adapters.payment.port import PayInWebhookEvent, TransferOutcomeEvent
from paysplit.common.errors import ForbiddenError
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from paysplit.modules.notifications import money_events
from paysplit.modules.reconciliation.service import reconcile
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits import service as split_service
from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecution
from paysplit.modules.webhooks.service import ingest_payment_event, ingest_transfer_outcome
from paysplit.worker import JOB_TYPE_EXECUTE_SPLIT, JOB_TYPE_SEND_EMAIL, Job, run_once

URL = "/api/v1/me/close-account"
PASSWORD = "StrongPass123!"  # noqa: S105
BODY = {"current_password": PASSWORD, "confirm": True}
HELD = "account.funds_received_after_closure"


def _drain(factory) -> None:
    run_once(factory, _StubEmailProvider(), batch_size=50)


def _status(factory, user_id) -> str:
    with factory() as session:
        return session.get(User, user_id).status


def _salary_balance(factory, user_id) -> int:
    with factory() as session:
        return session.scalar(
            select(LedgerAccount.cached_balance).where(
                LedgerAccount.user_id == user_id, LedgerAccount.account_type == "salary"
            )
        )


def _actions(factory) -> list[str]:
    with factory() as session:
        return list(session.scalars(select(AuditLog.action)))


def _templates(factory, user_id) -> list[str]:
    with factory() as session:
        jobs = session.scalars(select(Job).where(Job.job_type == JOB_TYPE_SEND_EMAIL))
        return [j.payload["template"] for j in jobs if j.payload["user_id"] == str(user_id)]


def _records(factory) -> tuple[int, ...]:
    with factory() as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (
                LedgerTransaction,
                LedgerEntry,
                SalaryPayment,
                SplitExecution,
                SplitRule,
                CollectionAccount,
            )
        )


def _event(account_number: str, reference: str, amount: int = 40_000) -> PayInWebhookEvent:
    return PayInWebhookEvent(
        provider="simulator",
        event_key=reference,
        event_type="salary.pay_in",
        provider_reference=reference,
        account_number=account_number,
        amount_kobo=amount,
        currency="NGN",
        paid_at=datetime.now(UTC),
        is_confirmed_pay_in=True,
        raw_metadata={"simulated": True},
    )


def _account(client, headers) -> str:
    response = client.post("/api/v1/salary-account", headers=headers)
    assert response.status_code in (200, 201), response.text
    return response.json()["account_number"]


def _active_wallet_rule(client, headers) -> str:
    wallet = client.post(
        "/api/v1/wallets", headers=headers, json={"name": "Emergency", "category": "emergency"}
    ).json()
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "All of it",
            "destination_type": "wallet",
            "wallet_id": wallet["id"],
            "method": "percentage",
            "value": 10_000,
            "priority": 1,
        },
    ).json()
    assert client.post(f"/api/v1/rules/{rule['id']}/activate", headers=headers).status_code == 200
    return wallet["id"]


def _payout_rule(client, headers) -> None:
    """Send every salary payment to a beneficiary."""
    beneficiary = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Rent",
            "category": "rent",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    ).json()
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Rent payout",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary["id"],
            "method": "percentage",
            "value": 10_000,
            "priority": 1,
        },
    ).json()
    assert client.post(f"/api/v1/rules/{rule['id']}/activate", headers=headers).status_code == 200


def test_closure_needs_the_password_and_an_explicit_yes(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api

    assert client.post(URL, json=BODY).status_code == 401
    for body in ({"current_password": PASSWORD}, BODY | {"confirm": False}, {"confirm": True}):
        assert client.post(URL, headers=headers, json=body).status_code == 422
    wrong = client.post(URL, headers=headers, json=BODY | {"current_password": "Nope12345!"})
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "INVALID_CURRENT_PASSWORD"
    assert _status(pg_session_factory, user.id) == "active"
    assert "account.closure_failed" in _actions(pg_session_factory)


def test_administrators_cannot_close_here(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    with pg_session_factory() as session:
        session.execute(update(User).where(User.id == user.id).values(role="admin"))
        session.commit()
    response = client.post(URL, headers=headers, json=BODY)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ADMIN_CLOSURE_NOT_ALLOWED"


def test_money_in_salary_or_wallets_blocks_closure(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "blocked")

    def blockers() -> list[str]:
        response = client.post(URL, headers=headers, json=BODY)
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "ACCOUNT_CLOSURE_BLOCKED"
        return response.json()["error"]["details"]["blockers"]

    assert blockers() == ["SALARY_BALANCE_NOT_ZERO"]
    _drain(pg_session_factory)  # the pay-in's split moves part of it to the wallet
    assert blockers() == ["SALARY_BALANCE_NOT_ZERO", "WALLET_BALANCE_NOT_ZERO"]
    assert _status(pg_session_factory, user.id) == "active"
    assert client.get("/api/v1/me", headers=headers).status_code == 200


def test_closing_ends_every_session_and_keeps_the_records(split_api, pg_session_factory):  # noqa: F811
    client, _user, _headers, settings = split_api
    # Sign-in refuses the fixture's `.test` address.
    user = _create_user(pg_session_factory, email="closing@example.com")
    headers = _auth_headers(user, settings.JWT_SECRET)
    _account(client, headers)
    _active_wallet_rule(client, headers)
    login = {"email": user.email, "password": PASSWORD}
    session_tokens = client.post("/api/v1/auth/login", json=login).json()
    before = _records(pg_session_factory)

    response = client.post(URL, headers=headers, json=BODY)

    assert response.status_code == 200, response.text
    assert response.json()["closed_at"]
    assert _records(pg_session_factory) == before
    assert _status(pg_session_factory, user.id) == "disabled"
    for method, path in (
        ("get", "/api/v1/me"),
        ("get", "/api/v1/dashboard"),
        ("get", "/api/v1/splits"),
        ("post", "/api/v1/salary-account"),
    ):
        assert getattr(client, method)(path, headers=headers).status_code == 401, path
    assert client.post(URL, headers=headers, json=BODY).status_code == 401
    refresh = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": session_tokens["refresh_token"]}
    )
    assert refresh.status_code == 401
    assert client.post("/api/v1/auth/login", json=login).status_code == 401
    with pg_session_factory() as session:
        assert session.scalar(select(SplitRule.status)) == "paused"
    assert "account.closed" in _actions(pg_session_factory)
    assert _templates(pg_session_factory, user.id) == ["account_closed"]


def test_pay_in_after_closure_is_credited_held_and_reported(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    number = _account(client, headers)
    _active_wallet_rule(client, headers)
    assert client.post(URL, headers=headers, json=BODY).status_code == 200

    with pg_session_factory() as session:
        assert ingest_payment_event(session, event=_event(number, "late-salary")) == "credited"
        session.commit()
    with pg_session_factory() as session:
        assert ingest_payment_event(session, event=_event(number, "late-salary")) == "duplicate"
        session.commit()

    with pg_session_factory() as session:
        payment = session.scalar(select(SalaryPayment))
        assert (payment.user_id, payment.status) == (user.id, "credited")
        assert payment.ledger_transaction_id is not None
        jobs = session.scalars(select(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT)).all()
        assert jobs == []
        payment_id = payment.id
    assert _salary_balance(pg_session_factory, user.id) == 40_000
    assert _actions(pg_session_factory).count(HELD) == 1
    assert _templates(pg_session_factory, user.id) == ["account_closed", "closed_account_funds"]

    def split_does_nothing() -> None:
        reconcile(pg_session_factory)
        _drain(pg_session_factory)
        with pg_session_factory() as session:
            assert (
                split_service.execute_split(session, payment_id=payment_id, trigger="automatic")
                is None
            )
            session.commit()
            assert session.scalar(select(func.count()).select_from(SplitExecution)) == 0

    split_does_nothing()
    # Support reopening the account must not release the money by itself either.
    with pg_session_factory() as session:
        session.execute(update(User).where(User.id == user.id).values(status="active"))
        session.commit()
    split_does_nothing()
    assert _salary_balance(pg_session_factory, user.id) == 40_000


def test_pending_payout_blocks_and_a_later_reversal_is_held(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    number = _account(client, headers)
    _payout_rule(client, headers)
    with pg_session_factory() as session:
        ingest_payment_event(session, event=_event(number, "paid-out"))
        session.commit()
        payment_id = session.scalar(select(SalaryPayment.id))
        split_service.execute_split(session, payment_id=payment_id, trigger="automatic")
        session.commit()

    blocked = client.post(URL, headers=headers, json=BODY)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["details"]["blockers"] == ["PAYOUTS_PENDING"]

    _drain(pg_session_factory)
    assert client.post(URL, headers=headers, json=BODY).status_code == 200
    with pg_session_factory() as session:
        transfer = session.scalar(select(BeneficiaryTransfer))
        assert transfer.status == "success"
        reversal = TransferOutcomeEvent(
            provider="simulator",
            event_key="reversed-after-closure",
            event_type="transfer.reversed",
            reference=transfer.reference,
            outcome="reversed",
            provider_transfer_id=transfer.provider_transfer_id,
        )
        assert ingest_transfer_outcome(session, event=reversal) == "processed"
        session.commit()

    assert _salary_balance(pg_session_factory, user.id) == 40_000
    assert _actions(pg_session_factory).count(HELD) == 1
    templates = _templates(pg_session_factory, user.id)
    assert "closed_account_funds" in templates and "payout_failed" not in templates


def test_retry_does_not_trust_the_user_loaded_before_closure(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    number = _account(client, headers)
    _payout_rule(client, headers)
    with pg_session_factory() as session:
        ingest_payment_event(session, event=_event(number, "to-retry"))
        session.commit()
        payment_id = session.scalar(select(SalaryPayment.id))
        execution = split_service.execute_split(session, payment_id=payment_id, trigger="automatic")
        session.commit()
        execution_id = execution.id
        reference = session.scalar(select(BeneficiaryTransfer.reference))
    with pg_session_factory() as session:
        ingest_transfer_outcome(
            session,
            event=TransferOutcomeEvent(
                provider="simulator",
                event_key="failed-first",
                event_type="transfer.failed",
                reference=reference,
                outcome="failed",
                provider_transfer_id=None,
            ),
        )
        session.commit()

    with pg_session_factory() as session:
        # Held, as a request holds its authenticated user: the identity map is weak.
        loaded = session.get(User, user.id)
        assert loaded.status == "active"
        with pg_session_factory() as other:
            other.execute(update(User).where(User.id == user.id).values(status="disabled"))
            other.commit()
        with pytest.raises(ForbiddenError) as refused:
            split_service.retry_failed_payouts(session, execution_id=execution_id, owner_id=user.id)
        assert refused.value.code == "ACCOUNT_INACTIVE"


def test_pay_in_arriving_while_closing_waits_and_is_held(
    split_api,  # noqa: F811
    pg_session_factory,
    monkeypatch,
):
    client, user, headers, _settings = split_api
    number = _account(client, headers)
    _active_wallet_rule(client, headers)
    checked, release = threading.Event(), threading.Event()
    notice = money_events.account_closed

    def pause_before_commit(session, **kwargs):
        notice(session, **kwargs)
        checked.set()
        assert release.wait(20)

    monkeypatch.setattr(money_events, "account_closed", pause_before_commit)

    def pay_in() -> str:
        with pg_session_factory() as session:
            outcome = ingest_payment_event(session, event=_event(number, "racing"))
            session.commit()
            return outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        closing = pool.submit(client.post, URL, headers=headers, json=BODY)
        try:
            assert checked.wait(20)
            paying = pool.submit(pay_in)
            with pytest.raises(FutureTimeout):
                paying.result(timeout=1)
        finally:
            release.set()
        assert closing.result(timeout=20).status_code == 200
        assert paying.result(timeout=20) == "credited"

    with pg_session_factory() as session:
        jobs = session.scalars(select(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT)).all()
        assert jobs == []
    assert _actions(pg_session_factory).count(HELD) == 1
    assert _salary_balance(pg_session_factory, user.id) == 40_000


def test_closing_while_a_pay_in_is_uncommitted_waits_and_is_refused(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    number = _account(client, headers)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pg_session_factory() as session:
            assert ingest_payment_event(session, event=_event(number, "first")) == "credited"
            closing = pool.submit(client.post, URL, headers=headers, json=BODY)
            with pytest.raises(FutureTimeout):
                closing.result(timeout=1)
            session.commit()
        response = closing.result(timeout=20)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"]["blockers"] == ["SALARY_BALANCE_NOT_ZERO"]
    assert _status(pg_session_factory, user.id) == "active"
    assert HELD not in _actions(pg_session_factory)


def test_another_users_account_is_untouched(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, settings = split_api
    other = _create_user(pg_session_factory, email="bystander@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)

    assert client.post(URL, headers=headers, json=BODY).status_code == 200
    assert client.get("/api/v1/me", headers=other_headers).status_code == 200
