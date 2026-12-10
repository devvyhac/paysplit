"""Dashboard summary: owner only, and every figure reconciles with the ledger."""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pytest
from sqlalchemy import func, select
from tests.integration.test_mock_transfers import _run_with_beneficiary
from tests.integration.test_money_event_emails import _Outbox, _transfers, _work
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

from paysplit.adapters.payment.port import PayInWebhookEvent, TransferOutcomeEvent
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.dashboard import service as dashboard_service
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.users import service as users_service
from paysplit.modules.users.models import UserProfile
from paysplit.modules.wallets.models import Wallet
from paysplit.modules.webhooks.service import ingest_payment_event, ingest_transfer_outcome

URL = "/api/v1/dashboard"


def _pay_in(session_factory, user_id, reference: str, amount_kobo: int) -> str:
    with session_factory() as session:
        account = session.scalar(
            select(CollectionAccount).where(CollectionAccount.user_id == user_id)
        )
        outcome = ingest_payment_event(
            session,
            event=PayInWebhookEvent(
                provider="simulator",
                event_key=reference,
                event_type="salary.pay_in",
                provider_reference=reference,
                account_number=account.account_number,
                amount_kobo=amount_kobo,
                currency="NGN",
                paid_at=datetime.now(UTC),
                is_confirmed_pay_in=True,
                raw_metadata={"simulated": True},
            ),
        )
        session.commit()
    return outcome


def _payment_id(session_factory, reference: str) -> str:
    with session_factory() as session:
        return str(
            session.scalar(
                select(SalaryPayment.id).where(SalaryPayment.provider_reference == reference)
            )
        )


def _ledger_figures(session_factory, user_id) -> dict[str, int]:
    """The same figures worked out from ledger entries alone (single paying user)."""
    with session_factory() as session:

        def total(*where) -> int:
            return int(
                session.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.signed_amount), 0))
                    .join(LedgerTransaction, LedgerTransaction.id == LedgerEntry.transaction_id)
                    .join(LedgerAccount, LedgerAccount.id == LedgerEntry.account_id)
                    .where(*where)
                )
            )

        salary = (LedgerAccount.user_id == user_id, LedgerAccount.account_type == "salary")
        wallet = (LedgerAccount.user_id == user_id, LedgerAccount.account_type == "wallet")
        event = LedgerTransaction.event_type
        return {
            "salary_received_kobo": total(*salary, event == "salary_pay_in"),
            "wallet_allocated_kobo": total(*wallet, event == "wallet_allocation"),
            # Settlements credit "external"; a reversal after success debits it again.
            "beneficiary_paid_kobo": total(
                LedgerAccount.account_type == "external",
                event.in_(("transfer_settle", "transfer_reversal")),
            ),
            "pending_payouts_kobo": total(LedgerAccount.account_type == "pending_payout"),
            "wallet_returned_kobo": total(*salary, event == "wallet_to_salary"),
            "remaining_salary_kobo": total(*salary),
            "total_wallet_balance_kobo": total(*wallet),
        }


def _check(client, headers, session_factory, user_id, **expected: int) -> dict:
    response = client.get(URL, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    ledger = _ledger_figures(session_factory, user_id)
    assert {key: body[key] for key in ledger} == ledger
    assert body["allocated_kobo"] == (body["wallet_allocated_kobo"] + body["beneficiary_paid_kobo"])
    assert body["salary_received_kobo"] == (
        body["allocated_kobo"]
        + body["pending_payouts_kobo"]
        + body["remaining_salary_kobo"]
        - body["wallet_returned_kobo"]
    )
    assert body["total_wallet_balance_kobo"] == sum(w["balance_kobo"] for w in body["wallets"])
    assert {key: body[key] for key in expected} == expected
    return body


def test_totals_reconcile_through_payout_outcomes_and_wallet_moves(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api

    def check(**expected: int) -> dict:
        return _check(client, headers, pg_session_factory, user.id, **expected)

    _run_with_beneficiary(split_api, pg_session_factory, "dash-first")
    check(
        salary_received_kobo=100_000,
        wallet_allocated_kobo=25_000,
        beneficiary_paid_kobo=0,
        pending_payouts_kobo=20_000,
        remaining_salary_kobo=55_000,
    )

    _work(pg_session_factory, _Outbox(), SimulatedPaymentAdapter())
    check(
        allocated_kobo=45_000,
        beneficiary_paid_kobo=20_000,
        pending_payouts_kobo=0,
        remaining_salary_kobo=55_000,
    )

    transfer = _transfers(pg_session_factory)[0]
    with pg_session_factory() as session:
        reversal = TransferOutcomeEvent(
            provider="simulator",
            event_key="dash-reversal",
            event_type="transfer.reversed",
            reference=transfer.reference,
            outcome="reversed",
            provider_transfer_id=transfer.provider_transfer_id,
        )
        assert ingest_transfer_outcome(session, event=reversal) == "processed"
        session.commit()
    check(allocated_kobo=25_000, beneficiary_paid_kobo=0, remaining_salary_kobo=75_000)

    wallet_id = client.get("/api/v1/wallets", headers=headers).json()["items"][0]["id"]
    moved = client.post(
        f"/api/v1/wallets/{wallet_id}/move-to-salary",
        headers=headers | {"Idempotency-Key": "dash-move"},
        json={"amount_kobo": 5_000},
    )
    assert moved.status_code == 200, moved.text
    body = check(
        wallet_allocated_kobo=25_000,
        wallet_returned_kobo=5_000,
        total_wallet_balance_kobo=20_000,
        remaining_salary_kobo=80_000,
    )
    assert [(w["id"], w["balance_kobo"]) for w in body["wallets"]] == [(wallet_id, 20_000)]

    # A second salary whose payout fails, then succeeds on retry.
    assert _pay_in(pg_session_factory, user.id, "dash-second", 100_000) == "credited"
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "dash-second-run"},
        json={"salary_payment_id": _payment_id(pg_session_factory, "dash-second"), "confirm": True},
    )
    assert run.status_code == 200, run.text
    failed = _transfers(pg_session_factory)[-1]
    provider = SimulatedPaymentAdapter({failed.reference: "failed"})
    _work(pg_session_factory, _Outbox(), provider)
    check(
        salary_received_kobo=200_000,
        beneficiary_paid_kobo=0,
        pending_payouts_kobo=0,
        remaining_salary_kobo=155_000,
    )

    retry_url = f"/api/v1/splits/{run.json()['execution']['id']}/retry-failed"
    assert client.post(retry_url, headers=headers).status_code == 200
    check(pending_payouts_kobo=20_000, remaining_salary_kobo=135_000)
    _work(pg_session_factory, _Outbox(), provider)
    check(
        salary_received_kobo=200_000,
        allocated_kobo=70_000,
        wallet_allocated_kobo=50_000,
        beneficiary_paid_kobo=20_000,
        pending_payouts_kobo=0,
        wallet_returned_kobo=5_000,
        remaining_salary_kobo=135_000,
        total_wallet_balance_kobo=45_000,
    )


def test_a_pay_in_during_the_read_does_not_mix_into_the_figures(
    split_api,  # noqa: F811
    pg_session_factory,
    monkeypatch,
):
    client, user, headers, _settings = split_api
    _run_with_beneficiary(split_api, pg_session_factory, "dash-snapshot")
    original = dashboard_service.type_totals

    def totals_then_pay_in(session, *, user_id):
        totals = original(session, user_id=user_id)
        assert _pay_in(pg_session_factory, user_id, "dash-concurrent", 7_000) == "credited"
        return totals

    monkeypatch.setattr(dashboard_service, "type_totals", totals_then_pay_in)
    body = client.get(URL, headers=headers).json()
    assert (body["salary_received_kobo"], body["remaining_salary_kobo"]) == (100_000, 55_000)

    monkeypatch.setattr(dashboard_service, "type_totals", original)
    _check(
        client,
        headers,
        pg_session_factory,
        user.id,
        salary_received_kobo=107_000,
        remaining_salary_kobo=62_000,
    )


def test_dashboard_is_owner_only_and_empty_before_any_money(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, settings = split_api
    _run_with_beneficiary(split_api, pg_session_factory, "dash-owner")
    other = _create_user(pg_session_factory, email="dashboard-other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)

    assert client.get(URL).status_code == 401
    # A user id in the query changes nothing: the figures belong to the token's owner.
    response = client.get(URL, params={"user_id": str(user.id)}, headers=other_headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["currency"] == "NGN"
    assert body["wallets"] == []
    assert {v for k, v in body.items() if k.endswith("_kobo")} == {0}
    assert body["expected_salary_day"] is body["next_expected_salary_date"] is None

    saved = client.put(
        "/api/v1/me/profile",
        headers=other_headers,
        json={"country": "NG", "phone": "+2348012345678", "expected_salary_day": 31},
    )
    assert saved.status_code == 200, saved.text
    body = client.get(URL, headers=other_headers).json()
    assert body["expected_salary_day"] == 31
    assert body["next_expected_salary_date"] == saved.json()["next_expected_salary_date"]

    with pg_session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Wallet)) == 1
        session.get(User, other.id).email_verified_at = None
        session.commit()
    unverified = client.get(URL, headers=other_headers)
    assert unverified.status_code == 403
    assert unverified.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


def test_dashboard_prompts_run_now_account_and_recent_activity(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, settings = split_api
    newcomer = _create_user(
        pg_session_factory, email="dashboard-new@example.test", kyc_approved=False
    )
    newcomer_headers = _auth_headers(newcomer, settings.JWT_SECRET)
    empty = client.get(URL, headers=newcomer_headers).json()
    assert [p["code"] for p in empty["prompts"]] == [
        "verify_identity",
        "create_split_rule",
        "set_expected_salary_day",
    ]
    with pg_session_factory() as session:
        session.delete(
            session.scalar(select(UserProfile).where(UserProfile.user_id == newcomer.id))
        )
        session.commit()
    unprofiled = client.get(URL, headers=newcomer_headers).json()
    assert [p["code"] for p in unprofiled["prompts"]][:2] == ["complete_profile", "verify_identity"]
    approved = _create_user(pg_session_factory, email="dashboard-approved@example.test")
    body = client.get(URL, headers=_auth_headers(approved, settings.JWT_SECRET)).json()
    assert body["prompts"][0]["code"] == "set_up_salary_account"
    assert empty["salary_account"] is None
    assert empty["recent_splits"] == empty["recent_transactions"] == []
    assert empty["run_now"] == {
        "available": False,
        "source": None,
        "amount_kobo": 0,
        "blockers": ["NO_UNSPLIT_PAYMENT"],
    }

    _prepare(split_api, pg_session_factory, "dash-waiting")
    body = client.get(URL, headers=headers).json()
    assert body["salary_account"]["status"] == "active"
    assert body["salary_account"]["account_number"]
    assert body["run_now"] == {
        "available": True,
        "source": "salary",
        "amount_kobo": 100_000,
        "blockers": [],
    }
    assert "create_split_rule" not in [p["code"] for p in body["prompts"]]
    assert [t["type"] for t in body["recent_transactions"]] == ["salary_received"]

    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "dash-waiting-run"},
        json={
            "salary_payment_id": _payment_id(pg_session_factory, "dash-waiting"),
            "confirm": True,
        },
    )
    assert run.status_code == 200, run.text
    body = client.get(URL, headers=headers).json()
    # The leftover balance can still be split.
    assert (body["run_now"]["source"], body["run_now"]["amount_kobo"]) == ("balance", 75_000)
    assert body["run_now"]["available"] is True
    assert [s["id"] for s in body["recent_splits"]] == [run.json()["execution"]["id"]]
    assert {t["type"] for t in body["recent_transactions"]} == {
        "salary_received",
        "wallet_allocation",
    }


@pytest.mark.parametrize(
    ("today", "paid", "awaited"),
    [
        # Nothing paid: awaited from the expected day on, until the next one replaces it.
        (date(2030, 3, 24), None, date(2030, 2, 25)),
        (date(2030, 3, 25), None, date(2030, 3, 25)),
        (date(2030, 4, 2), None, date(2030, 3, 25)),
        # A few days early or late is this month's salary.
        (date(2030, 3, 26), date(2030, 3, 20), None),
        (date(2030, 4, 2), date(2030, 4, 1), None),
        # Last month's late salary does not stand in for this month's.
        (date(2030, 3, 26), date(2030, 2, 28), date(2030, 3, 25)),
    ],
)
def test_dashboard_says_when_salary_is_still_awaited(
    split_api,  # noqa: F811
    pg_session_factory,
    monkeypatch,
    today,
    paid,
    awaited,
):
    client, user, headers, _settings = split_api
    _prepare(split_api, pg_session_factory, "dash-awaited")
    saved = client.put(
        "/api/v1/me/profile",
        headers=headers,
        json={"country": "NG", "phone": "+2348012345678", "expected_salary_day": 25},
    )
    assert saved.status_code == 200, saved.text
    with pg_session_factory() as session:
        session.scalar(
            select(CollectionAccount).where(CollectionAccount.user_id == user.id)
        ).created_at = datetime(2030, 1, 1, tzinfo=UTC)
        payment = session.scalar(
            select(SalaryPayment).where(SalaryPayment.provider_reference == "dash-awaited")
        )
        payment.paid_at = datetime.combine(paid or date(2029, 12, 25), time(12), UTC)
        session.commit()
    monkeypatch.setattr(users_service, "lagos_today", lambda: today)

    body = client.get(URL, headers=headers).json()
    assert body["salary_awaited_since"] == (awaited.isoformat() if awaited else None)


def test_nothing_is_awaited_from_before_the_salary_account_existed(
    split_api,  # noqa: F811
    pg_session_factory,
    monkeypatch,
):
    client, _user, headers, _settings = split_api
    _prepare(split_api, pg_session_factory, "dash-new-account")
    client.put(
        "/api/v1/me/profile",
        headers=headers,
        json={"country": "NG", "phone": "+2348012345678", "expected_salary_day": 1},
    )
    monkeypatch.setattr(users_service, "lagos_today", lambda: date(2020, 1, 15))
    assert client.get(URL, headers=headers).json()["salary_awaited_since"] is None
