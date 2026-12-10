"""Wallets CRUD service with atomic ledger backing & removal guard (E03-REQ-01, AD-3, AD-11)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from paysplit.common.errors import BadRequestError, ConflictError, NotFoundError
from paysplit.common.pagination import ExistingRuleSummary, decode_cursor, encode_cursor
from paysplit.core.kyc_types import RestrictedActionKind
from paysplit.core.ledger_rules import AccountType, plan_wallet_to_salary
from paysplit.core.money import Money
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc import service as kyc_service
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.rules.service import (
    destination_rule_summaries,
    lock_owner,
    pause_rules_for_removed_destination,
)
from paysplit.modules.splits.models import WalletSalaryRequest
from paysplit.modules.transactions.service import destination_totals
from paysplit.modules.wallets.models import Wallet
from paysplit.modules.wallets.schemas import (
    WalletCreateRequest,
    WalletListResponse,
    WalletResponse,
    WalletToSalaryResponse,
    WalletUpdateRequest,
)
from paysplit.worker import JOB_TYPE_EXECUTE_SPLIT, Job


def _to_response(
    wallet: Wallet,
    *,
    balance_kobo: int,
    totals: dict[tuple[str, uuid.UUID], int],
    existing_rule: ExistingRuleSummary | None = None,
) -> WalletResponse:
    return WalletResponse(
        id=wallet.id,
        name=wallet.name,
        category=wallet.category,
        description=wallet.description,
        target_amount_kobo=wallet.target_amount_kobo,
        balance_kobo=balance_kobo,
        total_allocated_kobo=totals.get(("wallet_allocation", wallet.id), 0),
        total_moved_back_kobo=totals.get(("wallet_to_salary", wallet.id), 0),
        currency=wallet.currency,
        ledger_account_id=wallet.ledger_account_id,
        existing_rule=existing_rule,
        archived_at=wallet.archived_at,
        created_at=wallet.created_at,
        updated_at=wallet.updated_at,
    )


def _get_owned_active_wallet(
    session: Session,
    *,
    user_id: uuid.UUID,
    wallet_id: uuid.UUID,
    for_update: bool = False,
) -> Wallet:
    stmt = select(Wallet).where(
        Wallet.id == wallet_id,
        Wallet.user_id == user_id,
        Wallet.archived_at.is_(None),
    )
    if for_update:
        stmt = stmt.with_for_update()
    wallet = session.scalars(stmt).first()
    if wallet is None:
        raise NotFoundError(
            code="WALLET_NOT_FOUND",
            message="Wallet not found.",
        )
    return wallet


def has_pending_wallet_activity(
    session: Session,
    user_id: uuid.UUID,
    wallet_id: uuid.UUID,
) -> bool:
    """Return True if a pending/processing split execution job exists for the user (AD-11)."""
    del wallet_id  # Reserved for E04 split_executions / transfers check.
    dialect_name = session.bind.dialect.name if session.bind is not None else ""
    stmt = select(Job).where(
        Job.job_type == JOB_TYPE_EXECUTE_SPLIT,
        Job.status.in_(("pending", "processing")),
    )
    if dialect_name == "postgresql":
        stmt = stmt.where(Job.payload.op("->>")("user_id") == str(user_id))
        return session.scalars(stmt.limit(1)).first() is not None

    jobs = session.scalars(stmt).all()
    user_id_str = str(user_id)
    return any(
        isinstance(job.payload, dict) and str(job.payload.get("user_id") or "") == user_id_str
        for job in jobs
    )


def create_wallet(
    session: Session,
    *,
    user: User,
    payload: WalletCreateRequest,
    ip_address: str | None = None,
) -> WalletResponse:
    """Create a wallet and its backing zero-balance LedgerAccount atomically."""
    ledger_account = ledger_service.create_user_ledger_account(
        session,
        user.id,
        AccountType.WALLET,
        currency="NGN",
    )
    wallet = Wallet(
        user_id=user.id,
        ledger_account_id=ledger_account.id,
        name=payload.name,
        category=payload.category,
        description=payload.description,
        target_amount_kobo=payload.target_amount_kobo,
        currency="NGN",
    )
    session.add(wallet)
    session.flush()

    audit_service.record(
        session,
        action="wallet.created",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="wallet",
        target_id=str(wallet.id),
        ip_address=ip_address,
        metadata={
            "category": wallet.category,
            "currency": wallet.currency,
            "has_target": wallet.target_amount_kobo is not None,
        },
    )
    session.commit()
    session.refresh(wallet)
    return _to_response(wallet, balance_kobo=0, totals={})


def list_wallets(
    session: Session,
    *,
    user: User,
    limit: int = 20,
    cursor: str | None = None,
) -> WalletListResponse:
    """List the authenticated user's non-archived wallets with cursor pagination."""
    stmt = select(Wallet).where(
        Wallet.user_id == user.id,
        Wallet.archived_at.is_(None),
    )
    if cursor is not None:
        cursor_dt, cursor_id = decode_cursor(cursor)
        stmt = stmt.where(tuple_(Wallet.created_at, Wallet.id) < (cursor_dt, cursor_id))

    stmt = stmt.order_by(Wallet.created_at.desc(), Wallet.id.desc()).limit(limit + 1)
    rows = list(session.scalars(stmt).all())

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )

    balances_by_account: dict[uuid.UUID, int] = {}
    if page_rows:
        account_ids = [w.ledger_account_id for w in page_rows]
        accounts = session.scalars(
            select(LedgerAccount)
            .where(LedgerAccount.id.in_(account_ids))
            .execution_options(populate_existing=True)
        ).all()
        balances_by_account = {acct.id: int(acct.cached_balance) for acct in accounts}

    rules = destination_rule_summaries(session, user.id, "wallet", [w.id for w in page_rows])
    totals = destination_totals(session, user_id=user.id)
    items = [
        _to_response(
            w,
            balance_kobo=balances_by_account.get(w.ledger_account_id, 0),
            totals=totals,
            existing_rule=rules.get(w.id),
        )
        for w in page_rows
    ]
    return WalletListResponse(items=items, next_cursor=next_cursor)


def get_wallet(
    session: Session,
    *,
    user: User,
    wallet_id: uuid.UUID,
) -> WalletResponse:
    """Fetch a single owner-scoped non-archived wallet."""
    wallet = _get_owned_active_wallet(session, user_id=user.id, wallet_id=wallet_id)
    balance_kobo = ledger_service.get_account_balance(session, wallet.ledger_account_id)
    rules = destination_rule_summaries(session, user.id, "wallet", [wallet.id])
    return _to_response(
        wallet,
        balance_kobo=balance_kobo,
        totals=destination_totals(session, user_id=user.id),
        existing_rule=rules.get(wallet.id),
    )


def update_wallet(
    session: Session,
    *,
    user: User,
    wallet_id: uuid.UUID,
    payload: WalletUpdateRequest,
    ip_address: str | None = None,
) -> WalletResponse:
    """Update mutable metadata/target on an owner-scoped non-archived wallet."""
    wallet = _get_owned_active_wallet(
        session,
        user_id=user.id,
        wallet_id=wallet_id,
        for_update=True,
    )
    fields_set = payload.model_fields_set
    if "name" in fields_set and payload.name is not None:
        wallet.name = payload.name
    if "category" in fields_set and payload.category is not None:
        wallet.category = payload.category
    if "description" in fields_set:
        wallet.description = payload.description
    if "target_amount_kobo" in fields_set:
        wallet.target_amount_kobo = payload.target_amount_kobo

    audit_service.record(
        session,
        action="wallet.updated",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="wallet",
        target_id=str(wallet.id),
        ip_address=ip_address,
        metadata={"updated_fields": sorted(fields_set)},
    )
    session.commit()
    session.refresh(wallet)
    balance_kobo = ledger_service.get_account_balance(session, wallet.ledger_account_id)
    rules = destination_rule_summaries(session, user.id, "wallet", [wallet.id])
    return _to_response(
        wallet,
        balance_kobo=balance_kobo,
        totals=destination_totals(session, user_id=user.id),
        existing_rule=rules.get(wallet.id),
    )


def archive_wallet(
    session: Session,
    *,
    user: User,
    wallet_id: uuid.UUID,
    ip_address: str | None = None,
) -> WalletResponse:
    """Soft-archive a wallet after row-locking its LedgerAccount and checking guards."""
    lock_owner(session, user.id)
    wallet = _get_owned_active_wallet(
        session,
        user_id=user.id,
        wallet_id=wallet_id,
        for_update=True,
    )
    ledger_account = session.scalars(
        select(LedgerAccount)
        .where(LedgerAccount.id == wallet.ledger_account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if ledger_account is None:
        raise NotFoundError(
            code="LEDGER_ACCOUNT_NOT_FOUND",
            message="Backing ledger account not found.",
        )

    balance_kobo = int(ledger_account.cached_balance)
    if balance_kobo != 0:
        raise ConflictError(
            code="WALLET_HAS_FUNDS",
            message="Cannot archive a wallet with a non-zero balance.",
            details={"balance_kobo": balance_kobo},
        )

    if has_pending_wallet_activity(session, user.id, wallet.id):
        raise ConflictError(
            code="WALLET_HAS_PENDING_ACTIVITY",
            message="Cannot archive a wallet while a salary split execution is pending.",
        )

    wallet.archived_at = datetime.now(UTC)
    pause_rules_for_removed_destination(session, user, "wallet", wallet.id, ip_address=ip_address)
    audit_service.record(
        session,
        action="wallet.archived",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="wallet",
        target_id=str(wallet.id),
        ip_address=ip_address,
        metadata={"currency": wallet.currency},
    )
    session.commit()
    session.refresh(wallet)
    totals = destination_totals(session, user_id=user.id)
    return _to_response(wallet, balance_kobo=0, totals=totals)


def move_wallet_to_salary(
    session: Session, *, user: User, wallet_id: uuid.UUID, amount_kobo: int, idempotency_key: str
) -> WalletToSalaryResponse:
    """Move funds once within the user's ledger; this never creates provider work."""
    key = idempotency_key.strip()
    if not key or len(key) > 128:
        raise BadRequestError(
            code="INVALID_IDEMPOTENCY_KEY", message="Provide a valid Idempotency-Key."
        )
    user = session.scalar(select(User).where(User.id == user.id).with_for_update())
    existing = session.scalar(
        select(WalletSalaryRequest).where(
            WalletSalaryRequest.user_id == user.id, WalletSalaryRequest.idempotency_key == key
        )
    )
    if existing:
        if existing.wallet_id != wallet_id or existing.amount_kobo != amount_kobo:
            raise ConflictError(
                code="IDEMPOTENCY_CONFLICT", message="This key was used for a different movement."
            )
        session.commit()
        return WalletToSalaryResponse(
            wallet_id=wallet_id,
            amount_kobo=amount_kobo,
            ledger_transaction_id=existing.ledger_transaction_id,
        )
    kyc_service.assert_kyc_approved(session, user, action="wallet_to_salary", for_update=True)
    wallet = _get_owned_active_wallet(
        session, user_id=user.id, wallet_id=wallet_id, for_update=True
    )
    account = session.scalar(
        select(CollectionAccount).where(CollectionAccount.user_id == user.id).with_for_update()
    )
    if account is None or account.status != "active":
        raise ConflictError(
            code="SALARY_ACCOUNT_UNAVAILABLE", message="An active salary account is required."
        )
    from paysplit.modules.splits.service import _usage

    daily, monthly = _usage(session, user.id, datetime.now(UTC))
    kyc_service.assert_can_disburse(
        session,
        user,
        amount_kobo,
        RestrictedActionKind.WALLET_TO_SALARY,
        daily_spent_kobo=daily,
        monthly_spent_kobo=monthly,
        for_update=True,
    )
    posting = ledger_service.post_plan(
        session,
        plan_wallet_to_salary(
            wallet_account_id=wallet.ledger_account_id,
            salary_account_id=account.ledger_account_id,
            amount=Money(amount_kobo, wallet.currency),
            transfer_reference=f"wallet_salary:{user.id}:{key}",
        ),
        metadata={
            "user_id": str(user.id),
            "wallet_id": str(wallet.id),
            "wallet_name": wallet.name,
            "wallet_category": wallet.category,
            "kind": "internal",
        },
    )
    request = WalletSalaryRequest(
        user_id=user.id,
        wallet_id=wallet.id,
        idempotency_key=key,
        amount_kobo=amount_kobo,
        ledger_transaction_id=posting.id,
    )
    session.add(request)
    session.flush()
    audit_service.record(
        session,
        action="wallet.moved_to_salary",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="wallet",
        target_id=str(wallet.id),
        metadata={"amount_kobo": amount_kobo, "ledger_transaction_id": str(posting.id)},
    )
    session.commit()
    return WalletToSalaryResponse(
        wallet_id=wallet.id, amount_kobo=amount_kobo, ledger_transaction_id=posting.id
    )
