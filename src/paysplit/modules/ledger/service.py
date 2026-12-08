"""PostgreSQL-backed double-entry ledger service (AD-2, AD-3, INV-1..INV-5)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.common.errors import BadRequestError, ConflictError, NotFoundError
from paysplit.core.ledger_rules import (
    NON_NEGATIVE_ACCOUNT_TYPES,
    SYSTEM_ACCOUNT_TYPES,
    AccountType,
    PostingEntry,
    PostingPlan,
    is_non_negative_account_type,
    plan_mirror_reversal,
    validate_posting_entries,
)
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction


@dataclass(frozen=True, slots=True)
class AccountVerificationResult:
    """Reconciliation comparison between cached_balance and SUM(ledger_entries.signed_amount)."""

    account_id: UUID
    cached_balance: int
    computed_balance: int
    is_balanced: bool


def _normalize_currency(currency: str) -> str:
    normalized = currency.strip().upper()
    if len(normalized) != 3 or not normalized.isalpha():
        raise BadRequestError(
            code="INVALID_CURRENCY",
            message=f"Currency must be a 3-letter ISO code, got {currency!r}.",
        )
    return normalized


def get_or_create_system_account(
    session: Session,
    account_type: AccountType | str,
    currency: str = "NGN",
) -> LedgerAccount:
    """Return or create the singleton system ledger account for (account_type, currency)."""
    try:
        acct_type = AccountType(account_type)
    except ValueError as exc:
        raise BadRequestError(
            code="INVALID_ACCOUNT_TYPE",
            message=f"Unknown ledger account type: {account_type!r}.",
        ) from exc
    if acct_type not in SYSTEM_ACCOUNT_TYPES:
        raise BadRequestError(
            code="INVALID_SYSTEM_ACCOUNT_TYPE",
            message=f"{acct_type.value!r} is not a system account type.",
        )

    norm_currency = _normalize_currency(currency)
    existing = session.scalar(
        select(LedgerAccount).where(
            LedgerAccount.user_id.is_(None),
            LedgerAccount.account_type == acct_type.value,
            LedgerAccount.currency == norm_currency,
        )
    )
    if existing is not None:
        return existing

    account = LedgerAccount(
        user_id=None,
        account_type=acct_type.value,
        currency=norm_currency,
        cached_balance=0,
    )
    try:
        with session.begin_nested():
            session.add(account)
            session.flush()
        return account
    except IntegrityError:
        existing = session.scalar(
            select(LedgerAccount).where(
                LedgerAccount.user_id.is_(None),
                LedgerAccount.account_type == acct_type.value,
                LedgerAccount.currency == norm_currency,
            )
        )
        if existing is not None:
            return existing
        raise


def create_user_ledger_account(
    session: Session,
    user_id: UUID,
    account_type: AccountType | str,
    currency: str = "NGN",
) -> LedgerAccount:
    """Create a new user-owned ledger account (salary or wallet) with zero initial balance."""
    try:
        acct_type = AccountType(account_type)
    except ValueError as exc:
        raise BadRequestError(
            code="INVALID_ACCOUNT_TYPE",
            message=f"Unknown ledger account type: {account_type!r}.",
        ) from exc
    if acct_type not in NON_NEGATIVE_ACCOUNT_TYPES:
        raise BadRequestError(
            code="INVALID_USER_ACCOUNT_TYPE",
            message=f"{acct_type.value!r} is not a user ledger account type.",
        )

    norm_currency = _normalize_currency(currency)
    account = LedgerAccount(
        user_id=user_id,
        account_type=acct_type.value,
        currency=norm_currency,
        cached_balance=0,
    )
    session.add(account)
    session.flush()
    return account


def get_account_balance(session: Session, account_id: UUID) -> int:
    """Return the current cached balance in kobo for the given ledger account."""
    account = session.scalar(
        select(LedgerAccount)
        .where(LedgerAccount.id == account_id)
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise NotFoundError(
            code="LEDGER_ACCOUNT_NOT_FOUND",
            message="Ledger account not found.",
            details={"account_id": str(account_id)},
        )
    return int(account.cached_balance)


def post_transaction(
    session: Session,
    *,
    entries: Sequence[PostingEntry],
    idempotency_key: str,
    event_type: str = "ledger_posting",
    reference: str | None = None,
    reversed_transaction_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> LedgerTransaction:
    """Post a balanced double-entry transaction with deterministic row locks and idempotency."""
    clean_key = idempotency_key.strip()
    if not clean_key:
        raise BadRequestError(
            code="INVALID_IDEMPOTENCY_KEY",
            message="idempotency_key must not be empty.",
        )

    try:
        currency = validate_posting_entries(entries)
    except (TypeError, ValueError) as exc:
        raise BadRequestError(
            code="INVALID_LEDGER_POSTING",
            message=str(exc),
        ) from exc

    existing = session.scalar(
        select(LedgerTransaction).where(LedgerTransaction.idempotency_key == clean_key)
    )
    if existing is not None:
        return existing

    deltas: dict[UUID, int] = defaultdict(int)
    for entry in entries:
        deltas[entry.account_id] += entry.signed_amount

    ordered_ids = sorted(deltas.keys())
    locked_accounts = list(
        session.scalars(
            select(LedgerAccount)
            .where(LedgerAccount.id.in_(ordered_ids))
            .order_by(LedgerAccount.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    accounts_by_id = {acct.id: acct for acct in locked_accounts}

    for account_id in ordered_ids:
        account = accounts_by_id.get(account_id)
        if account is None:
            raise NotFoundError(
                code="LEDGER_ACCOUNT_NOT_FOUND",
                message="Ledger account not found.",
                details={"account_id": str(account_id)},
            )
        if account.currency != currency:
            raise BadRequestError(
                code="CURRENCY_MISMATCH",
                message=(
                    f"Account {account_id} currency {account.currency} "
                    f"does not match posting currency {currency}."
                ),
            )
        projected = account.cached_balance + deltas[account_id]
        if is_non_negative_account_type(account.account_type) and projected < 0:
            raise BadRequestError(
                code="INSUFFICIENT_FUNDS",
                message="Insufficient funds for ledger debit.",
                details={
                    "account_id": str(account_id),
                    "available_kobo": account.cached_balance,
                    "delta_kobo": deltas[account_id],
                },
            )

    tx = LedgerTransaction(
        idempotency_key=clean_key,
        event_type=event_type,
        reference=reference or clean_key,
        reversed_transaction_id=reversed_transaction_id,
        metadata_json=dict(metadata) if metadata else {},
    )
    tx_entries = [
        LedgerEntry(
            transaction=tx,
            account_id=entry.account_id,
            signed_amount=entry.signed_amount,
            currency=entry.currency,
        )
        for entry in entries
    ]

    try:
        with session.begin_nested():
            session.add(tx)
            session.add_all(tx_entries)
            session.flush()
    except IntegrityError as exc:
        existing_on_race = session.scalar(
            select(LedgerTransaction).where(LedgerTransaction.idempotency_key == clean_key)
        )
        if existing_on_race is not None:
            return existing_on_race
        if reversed_transaction_id is not None:
            already_reversed = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.reversed_transaction_id == reversed_transaction_id
                )
            )
            if already_reversed is not None:
                raise ConflictError(
                    code="ALREADY_REVERSED",
                    message="Transaction has already been reversed.",
                    details={"reversed_transaction_id": str(reversed_transaction_id)},
                ) from exc
        raise

    for account_id in ordered_ids:
        accounts_by_id[account_id].cached_balance += deltas[account_id]
    session.flush()
    return tx


def post_plan(
    session: Session,
    plan: PostingPlan,
    *,
    metadata: dict[str, Any] | None = None,
) -> LedgerTransaction:
    """Persist a validated pure-core PostingPlan."""
    return post_transaction(
        session,
        entries=plan.entries,
        idempotency_key=plan.idempotency_key,
        event_type=plan.event_type,
        reference=plan.reference,
        metadata=metadata,
    )


def verify_account(session: Session, account_id: UUID) -> AccountVerificationResult:
    """Compare cached_balance against SUM(ledger_entries.signed_amount) for an account."""
    account = session.scalar(
        select(LedgerAccount)
        .where(LedgerAccount.id == account_id)
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise NotFoundError(
            code="LEDGER_ACCOUNT_NOT_FOUND",
            message="Ledger account not found.",
            details={"account_id": str(account_id)},
        )
    computed = session.scalar(
        select(func.coalesce(func.sum(LedgerEntry.signed_amount), 0)).where(
            LedgerEntry.account_id == account_id
        )
    )
    computed_int = int(computed or 0)
    return AccountVerificationResult(
        account_id=account.id,
        cached_balance=int(account.cached_balance),
        computed_balance=computed_int,
        is_balanced=int(account.cached_balance) == computed_int,
    )


def reverse_transaction(
    session: Session,
    transaction_id: UUID,
    idempotency_key: str,
    *,
    metadata: dict[str, Any] | None = None,
) -> LedgerTransaction:
    """Post a linked mirror reversal for an unreversed ledger transaction (E02-REQ-04)."""
    clean_key = idempotency_key.strip()
    if not clean_key:
        raise BadRequestError(
            code="INVALID_IDEMPOTENCY_KEY",
            message="idempotency_key must not be empty.",
        )

    existing_by_key = session.scalar(
        select(LedgerTransaction).where(LedgerTransaction.idempotency_key == clean_key)
    )
    if existing_by_key is not None:
        return existing_by_key

    original = session.get(LedgerTransaction, transaction_id)
    if original is None:
        raise NotFoundError(
            code="LEDGER_TRANSACTION_NOT_FOUND",
            message="Ledger transaction not found.",
            details={"transaction_id": str(transaction_id)},
        )

    existing_reversal = session.scalar(
        select(LedgerTransaction).where(
            LedgerTransaction.reversed_transaction_id == transaction_id
        )
    )
    if existing_reversal is not None:
        raise ConflictError(
            code="ALREADY_REVERSED",
            message="Transaction has already been reversed.",
            details={"transaction_id": str(transaction_id)},
        )

    original_entries = [
        PostingEntry(
            account_id=entry.account_id,
            signed_amount=entry.signed_amount,
            currency=entry.currency,
        )
        for entry in original.entries
    ]
    plan = plan_mirror_reversal(
        original_entries=original_entries,
        original_reference=original.reference,
        idempotency_key=clean_key,
    )
    return post_transaction(
        session,
        entries=plan.entries,
        idempotency_key=plan.idempotency_key,
        event_type=plan.event_type,
        reference=plan.reference,
        reversed_transaction_id=original.id,
        metadata=metadata,
    )
