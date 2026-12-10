"""Salary payments and balances: owner only, masked, paginated and equal to the ledger."""

from __future__ import annotations

from sqlalchemy import func, select
from tests.integration.test_dashboard import _pay_in, _payment_id
from tests.integration.test_mock_transfers import _run_with_beneficiary
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import split_api  # noqa: F401

from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry

PAYMENTS = "/api/v1/salary-payments"
BALANCES = "/api/v1/balances"


def _account_number(session_factory, user_id) -> str:
    with session_factory() as session:
        return session.scalar(
            select(CollectionAccount.account_number).where(CollectionAccount.user_id == user_id)
        )


def _entry_sum(session_factory, *where) -> int:
    with session_factory() as session:
        return int(
            session.scalar(
                select(func.coalesce(func.sum(LedgerEntry.signed_amount), 0))
                .join(LedgerAccount, LedgerAccount.id == LedgerEntry.account_id)
                .where(*where)
            )
        )


def test_salary_payments_are_paged_masked_and_show_their_split(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    _run_with_beneficiary(split_api, pg_session_factory, "pay-first")
    assert _pay_in(pg_session_factory, user.id, "pay-second", 40_000) == "credited"
    first_id = _payment_id(pg_session_factory, "pay-first")
    second_id = _payment_id(pg_session_factory, "pay-second")

    response = client.get(PAYMENTS, headers=headers, params={"limit": 1})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    page = response.json()
    assert (page["total"], page["limit"], page["offset"]) == (2, 1, 0)
    assert [p["id"] for p in page["items"]] == [second_id]
    assert page["items"][0]["split_execution_id"] is page["items"][0]["split_status"] is None

    older = client.get(PAYMENTS, headers=headers, params={"limit": 1, "offset": 1}).json()
    [first] = older["items"]
    number = _account_number(pg_session_factory, user.id)
    assert first["id"] == first_id
    assert (first["amount_kobo"], first["status"]) == (100_000, "credited")
    assert first["account_number_masked"] == "*" * 6 + number[-4:]
    assert number not in response.text
    [run] = client.get("/api/v1/splits", headers=headers).json()["items"]
    assert (first["split_execution_id"], first["split_status"]) == (run["id"], run["status"])

    detail = client.get(f"{PAYMENTS}/{first_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json() == first
    transaction = client.get(f"/api/v1/transactions/{first['transaction_id']}", headers=headers)
    assert transaction.json()["amount_kobo"] == 100_000

    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert client.get(PAYMENTS, headers=headers, params=params).status_code == 422


def test_balances_equal_the_ledger_entries(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    _run_with_beneficiary(split_api, pg_session_factory, "balance-first")

    response = client.get(BALANCES, headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    number = _account_number(pg_session_factory, user.id)
    assert body["salary_account"]["account_number_masked"] == "*" * 6 + number[-4:]
    assert number not in response.text
    mine = LedgerAccount.user_id == user.id
    assert body["remaining_salary_kobo"] == _entry_sum(
        pg_session_factory, mine, LedgerAccount.account_type == "salary"
    )
    assert body["total_wallet_balance_kobo"] == _entry_sum(
        pg_session_factory, mine, LedgerAccount.account_type == "wallet"
    )
    # Only one user is paying out, so the shared pending-payout account is all theirs.
    assert body["pending_payouts_kobo"] == _entry_sum(
        pg_session_factory, LedgerAccount.account_type == "pending_payout"
    )
    assert body["pending_payouts_kobo"] == 20_000
    assert [w["balance_kobo"] for w in body["wallets"]] == [25_000]
    dashboard = client.get("/api/v1/dashboard", headers=headers).json()
    for key in (
        "remaining_salary_kobo",
        "wallets",
        "total_wallet_balance_kobo",
        "pending_payouts_kobo",
    ):
        assert body[key] == dashboard[key]


def test_salary_payments_and_balances_are_owner_only(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, settings = split_api
    _run_with_beneficiary(split_api, pg_session_factory, "owner-first")
    payment_id = _payment_id(pg_session_factory, "owner-first")
    other = _create_user(pg_session_factory, email="views-other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)

    for url in (PAYMENTS, f"{PAYMENTS}/{payment_id}", BALANCES):
        assert client.get(url).status_code == 401

    hidden = client.get(f"{PAYMENTS}/{payment_id}", headers=other_headers)
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "SALARY_PAYMENT_NOT_FOUND"
    listed = client.get(PAYMENTS, headers=other_headers, params={"user_id": str(user.id)}).json()
    assert (listed["total"], listed["items"]) == (0, [])
    assert client.get(BALANCES, headers=other_headers).json() == {
        "currency": "NGN",
        "salary_account": None,
        "remaining_salary_kobo": 0,
        "wallets": [],
        "total_wallet_balance_kobo": 0,
        "pending_payouts_kobo": 0,
    }
