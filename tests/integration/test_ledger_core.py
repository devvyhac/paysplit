"""Real-PostgreSQL integration tests for immutable ledger, locks, and reversals."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from paysplit.common.errors import BadRequestError, ConflictError
from paysplit.core.ledger_rules import AccountType, PostingEntry, plan_salary_pay_in
from paysplit.core.money import Money
from paysplit.modules.auth.models import User
from paysplit.modules.ledger.models import LedgerEntry, LedgerTransaction
from paysplit.modules.ledger.service import (
    create_user_ledger_account,
    get_account_balance,
    get_or_create_system_account,
    post_plan,
    post_transaction,
    reverse_transaction,
    verify_account,
)


def _create_user(session: Session) -> User:
    user = User(
        email=f"ledger-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="argon2-test-hash",
        first_name="Ada",
        last_name="Obi",
        role="user",
        status="active",
    )
    session.add(user)
    session.flush()
    return user


def test_balanced_posting_and_idempotency_replay(pg_session_factory: sessionmaker[Session]) -> None:
    with pg_session_factory() as session:
        user = _create_user(session)
        ext = get_or_create_system_account(session, AccountType.EXTERNAL, "NGN")
        salary = create_user_ledger_account(session, user.id, AccountType.SALARY, "NGN")

        plan = plan_salary_pay_in(
            external_account_id=ext.id,
            salary_account_id=salary.id,
            amount=Money(500_000, "NGN"),
            provider_reference="ps_payin_001",
        )
        tx1 = post_plan(session, plan)
        session.commit()

        assert get_account_balance(session, ext.id) == -500_000
        assert get_account_balance(session, salary.id) == 500_000

        # Idempotent replay with same idempotency_key writes nothing and leaves balances unchanged
        tx2 = post_plan(session, plan)
        session.commit()
        assert tx2.id == tx1.id

        tx_count = session.scalar(select(func.count(LedgerTransaction.id)))
        entry_count = session.scalar(select(func.count(LedgerEntry.id)))
        assert tx_count == 1
        assert entry_count == 2
        assert get_account_balance(session, salary.id) == 500_000


def test_invalid_postings_rejected_before_db_write(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory() as session:
        user = _create_user(session)
        ext = get_or_create_system_account(session, AccountType.EXTERNAL, "NGN")
        salary = create_user_ledger_account(session, user.id, AccountType.SALARY, "NGN")
        session.commit()

        with pytest.raises(BadRequestError):
            post_transaction(session, entries=[], idempotency_key="bad_empty")

        with pytest.raises(BadRequestError):
            post_transaction(
                session,
                entries=[PostingEntry(ext.id, -5000), PostingEntry(salary.id, 4000)],
                idempotency_key="bad_unbalanced",
            )

        with pytest.raises(BadRequestError):
            post_transaction(
                session,
                entries=[PostingEntry(ext.id, 0), PostingEntry(salary.id, 0)],
                idempotency_key="bad_zero",
            )

        with pytest.raises(BadRequestError):
            post_transaction(
                session,
                entries=[
                    PostingEntry(ext.id, -5000, "NGN"),
                    PostingEntry(salary.id, 5000, "USD"),
                ],
                idempotency_key="bad_mixed_currency",
            )

        assert session.scalar(select(func.count(LedgerTransaction.id))) == 0


def test_ledger_immutability_triggers_block_update_and_delete(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory() as session:
        user = _create_user(session)
        ext = get_or_create_system_account(session, AccountType.EXTERNAL, "NGN")
        salary = create_user_ledger_account(session, user.id, AccountType.SALARY, "NGN")
        tx = post_plan(
            session,
            plan_salary_pay_in(
                external_account_id=ext.id,
                salary_account_id=salary.id,
                amount=Money(10_000, "NGN"),
                provider_reference="ps_immutable_001",
            ),
        )
        session.commit()
        tx_id = tx.id
        entry_id = tx.entries[0].id

    with pg_session_factory() as session:
        with pytest.raises(DBAPIError, match="immutable"):
            session.execute(
                text("UPDATE ledger_entries SET signed_amount = 999 WHERE id = :id"),
                {"id": entry_id},
            )
        session.rollback()

        with pytest.raises(DBAPIError, match="immutable"):
            session.execute(
                text("DELETE FROM ledger_entries WHERE id = :id"),
                {"id": entry_id},
            )
        session.rollback()

        with pytest.raises(DBAPIError, match="immutable"):
            session.execute(
                text("UPDATE ledger_transactions SET reference = 'tampered' WHERE id = :id"),
                {"id": tx_id},
            )
        session.rollback()

        with pytest.raises(DBAPIError, match="immutable"):
            session.execute(
                text("DELETE FROM ledger_transactions WHERE id = :id"),
                {"id": tx_id},
            )
        session.rollback()


def test_concurrent_full_balance_debits_allow_exactly_one_success(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory() as session:
        user = _create_user(session)
        ext = get_or_create_system_account(session, AccountType.EXTERNAL, "NGN")
        pending = get_or_create_system_account(session, AccountType.PENDING_PAYOUT, "NGN")
        salary = create_user_ledger_account(session, user.id, AccountType.SALARY, "NGN")
        post_plan(
            session,
            plan_salary_pay_in(
                external_account_id=ext.id,
                salary_account_id=salary.id,
                amount=Money(10_000, "NGN"),
                provider_reference="ps_race_fund",
            ),
        )
        session.commit()
        salary_id = salary.id
        pending_id = pending.id

    barrier = threading.Barrier(2)

    def _debit(idx: int) -> str:
        with pg_session_factory() as thread_session:
            barrier.wait(timeout=10)
            try:
                post_transaction(
                    thread_session,
                    entries=[
                        PostingEntry(salary_id, -10_000, "NGN"),
                        PostingEntry(pending_id, 10_000, "NGN"),
                    ],
                    idempotency_key=f"race_debit_{idx}",
                    event_type="transfer_reserve",
                )
                thread_session.commit()
                return "success"
            except BadRequestError as exc:
                thread_session.rollback()
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_debit, [1, 2]))

    assert sorted(results) == ["INSUFFICIENT_FUNDS", "success"]

    with pg_session_factory() as session:
        assert get_account_balance(session, salary_id) == 0
        verification = verify_account(session, salary_id)
        assert verification.is_balanced is True
        assert verification.cached_balance == 0
        assert verification.computed_balance == 0


def test_verify_account_detects_cache_tampering(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory() as session:
        user = _create_user(session)
        ext = get_or_create_system_account(session, AccountType.EXTERNAL, "NGN")
        salary = create_user_ledger_account(session, user.id, AccountType.SALARY, "NGN")
        post_plan(
            session,
            plan_salary_pay_in(
                external_account_id=ext.id,
                salary_account_id=salary.id,
                amount=Money(25_000, "NGN"),
                provider_reference="ps_verify_001",
            ),
        )
        session.commit()

        ok = verify_account(session, salary.id)
        assert ok.is_balanced is True
        assert ok.cached_balance == 25_000
        assert ok.computed_balance == 25_000

        session.execute(
            text("UPDATE ledger_accounts SET cached_balance = 999999 WHERE id = :id"),
            {"id": salary.id},
        )
        session.commit()

        tampered = verify_account(session, salary.id)
        assert tampered.is_balanced is False
        assert tampered.cached_balance == 999_999
        assert tampered.computed_balance == 25_000


def test_linked_reversal_and_double_reversal_rejection(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory() as session:
        user = _create_user(session)
        ext = get_or_create_system_account(session, AccountType.EXTERNAL, "NGN")
        salary = create_user_ledger_account(session, user.id, AccountType.SALARY, "NGN")
        original = post_plan(
            session,
            plan_salary_pay_in(
                external_account_id=ext.id,
                salary_account_id=salary.id,
                amount=Money(75_000, "NGN"),
                provider_reference="ps_rev_orig",
            ),
        )
        session.commit()

        reversal = reverse_transaction(session, original.id, "rev_key_1")
        session.commit()

        assert reversal.reversed_transaction_id == original.id
        assert get_account_balance(session, salary.id) == 0
        assert get_account_balance(session, ext.id) == 0

        # Replaying same reversal idempotency_key returns the same reversal
        replay = reverse_transaction(session, original.id, "rev_key_1")
        assert replay.id == reversal.id

        # Second reversal of the same original transaction with a new key is rejected
        with pytest.raises(ConflictError, match="already been reversed"):
            reverse_transaction(session, original.id, "rev_key_2")


def test_post_transaction_refreshes_stale_identity_map_on_lock(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory() as session_a:
        user = _create_user(session_a)
        ext = get_or_create_system_account(session_a, AccountType.EXTERNAL, "NGN")
        salary = create_user_ledger_account(session_a, user.id, AccountType.SALARY, "NGN")
        pending = get_or_create_system_account(session_a, AccountType.PENDING_PAYOUT, "NGN")
        session_a.commit()

        # session_a holds salary in identity map with cached_balance=0 (expire_on_commit=False).
        # session_b credits 50_000 kobo to salary and commits.
        with pg_session_factory() as session_b:
            post_plan(
                session_b,
                plan_salary_pay_in(
                    external_account_id=ext.id,
                    salary_account_id=salary.id,
                    amount=Money(50_000, "NGN"),
                    provider_reference="ps_refresh_001",
                ),
            )
            session_b.commit()

        # session_a debits 30_000 kobo; FOR UPDATE with populate_existing=True must see 50_000.
        post_transaction(
            session_a,
            entries=[
                PostingEntry(salary.id, -30_000, "NGN"),
                PostingEntry(pending.id, 30_000, "NGN"),
            ],
            idempotency_key="refresh_debit_001",
            event_type="transfer_reserve",
        )
        session_a.commit()

        assert get_account_balance(session_a, salary.id) == 20_000
        assert verify_account(session_a, salary.id).is_balanced is True
