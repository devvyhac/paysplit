"""PostgreSQL coverage for the user-scoped idempotent wallet return API."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _auth_headers, _create_user

from paysplit.core.ledger_rules import AccountType, PostingEntry
from paysplit.main import create_app
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from paysplit.modules.ledger.service import get_or_create_system_account, post_transaction
from paysplit.modules.wallets.models import Wallet


def test_wallet_to_salary_is_atomic_and_replay_safe(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="simulator")
    app = create_app(settings)
    app.state.session_factory = pg_session_factory
    try:
        user = _create_user(pg_session_factory, email="wallet-return@example.test")
        headers = _auth_headers(user, settings.JWT_SECRET)
        with TestClient(app) as client:
            assert client.post("/api/v1/salary-account", headers=headers).status_code == 201
            wallet_response = client.post(
                "/api/v1/wallets",
                headers=headers,
                json={"name": "Emergency", "category": "emergency"},
            )
            assert wallet_response.status_code == 201
            wallet_id = wallet_response.json()["id"]
            with pg_session_factory() as session:
                wallet = session.get(Wallet, wallet_id)
                external = get_or_create_system_account(session, AccountType.EXTERNAL)
                post_transaction(
                    session,
                    entries=(
                        PostingEntry(external.id, -10_000),
                        PostingEntry(wallet.ledger_account_id, 10_000),
                    ),
                    idempotency_key=f"test_wallet_funding:{wallet_id}",
                    event_type="test_funding",
                )
                session.commit()

            endpoint = f"/api/v1/wallets/{wallet_id}/move-to-salary"
            request_headers = headers | {"Idempotency-Key": "return-1"}
            moved = client.post(endpoint, headers=request_headers, json={"amount_kobo": 3_000})
            replay = client.post(endpoint, headers=request_headers, json={"amount_kobo": 3_000})
            assert moved.status_code == 200, moved.text
            assert replay.json()["ledger_transaction_id"] == moved.json()["ledger_transaction_id"]
            conflict = client.post(
                endpoint,
                headers=request_headers,
                json={"amount_kobo": 3_001},
            )
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            client.patch(
                f"/api/v1/wallets/{wallet_id}", headers=headers, json={"category": "travel"}
            )
            (listed,) = client.get(
                "/api/v1/transactions?type=wallet_to_salary", headers=headers
            ).json()["items"]
            assert listed["category"] == "emergency"
            insufficient = client.post(
                endpoint,
                headers=headers | {"Idempotency-Key": "return-too-much"},
                json={"amount_kobo": 8_000},
            )
            assert insufficient.status_code == 400
            assert insufficient.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
            assert (
                client.post(endpoint, headers=headers, json={"amount_kobo": 3_000}).status_code
                == 422
            )

            with pg_session_factory() as session:
                wallet = session.get(Wallet, wallet_id)
                salary = session.scalar(
                    select(CollectionAccount).where(CollectionAccount.user_id == user.id)
                )
                wallet_account = session.get(LedgerAccount, wallet.ledger_account_id)
                salary_account = session.get(LedgerAccount, salary.ledger_account_id)
                assert wallet_account.cached_balance == 7_000
                assert salary_account.cached_balance == 3_000
                transaction = session.scalar(
                    select(LedgerTransaction).where(
                        LedgerTransaction.idempotency_key == f"wallet_salary:{user.id}:return-1"
                    )
                )
                assert transaction is not None
                assert (
                    sum(
                        session.scalars(
                            select(LedgerEntry.signed_amount).where(
                                LedgerEntry.transaction_id == transaction.id
                            )
                        )
                    )
                    == 0
                )
    finally:
        app.state.engine.dispose()
