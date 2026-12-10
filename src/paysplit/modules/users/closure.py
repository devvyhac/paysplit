"""Account closure (FR-25): disable login, keep every financial record.

A closed account is `users.status = 'disabled'`. Nothing is deleted, and the salary account
stays open at the provider, so money sent to it afterwards is still credited to its owner's
ledger and held there (see `money_events.funds_held_after_closure`).

The owner's row lock is what makes this safe against splits, payouts and pay-ins: all of them
take it before they decide anything about the account.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session

from paysplit.common.errors import BadRequestError, ConflictError, ForbiddenError
from paysplit.common.security import verify_password
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import CLOSED_STATUS, OneTimeToken, RefreshToken, User
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.notifications import money_events
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecution
from paysplit.modules.users.schemas import CloseAccountRequest, CloseAccountResponse


def _blockers(session: Session, user: User) -> list[str]:
    """Why the account cannot be closed now. Locks the owner's ledger accounts."""
    accounts = session.execute(
        select(LedgerAccount.account_type, LedgerAccount.cached_balance)
        .where(LedgerAccount.user_id == user.id)
        .order_by(LedgerAccount.id)
        .with_for_update()
    ).all()
    blockers = [
        f"{kind.upper()}_BALANCE_NOT_ZERO"
        for kind in ("salary", "wallet")
        if any(row.account_type == kind and row.cached_balance != 0 for row in accounts)
    ]
    pending = session.scalar(
        select(
            exists().where(
                BeneficiaryTransfer.user_id == user.id,
                BeneficiaryTransfer.status.in_(("pending", "processing")),
            )
            | exists().where(SplitExecution.user_id == user.id, SplitExecution.status == "pending")
        )
    )
    if pending:
        blockers.append("PAYOUTS_PENDING")
    return blockers


def close_account(
    session: Session, *, user: User, payload: CloseAccountRequest, ip_address: str | None
) -> CloseAccountResponse:
    """Close the caller's own account after re-checking their password."""
    # Everything below must see what committed while this request waited for the lock.
    # NO KEY UPDATE still excludes every money path, but lets an in-flight token rotation
    # insert its successor instead of deadlocking with the revocation below.
    session.refresh(user, with_for_update={"key_share": True})
    if user.status != "active":
        raise ForbiddenError(code="ACCOUNT_INACTIVE", message="The account is not active.")
    if user.role != "user":
        raise ForbiddenError(
            code="ADMIN_CLOSURE_NOT_ALLOWED",
            message="Administrator accounts cannot be closed here.",
        )
    if not verify_password(payload.current_password, user.password_hash):
        audit_service.record(
            session,
            action="account.closure_failed",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
        )
        session.commit()
        # Not a 401: the access token is valid, so clients must not try to refresh it.
        raise BadRequestError(
            code="INVALID_CURRENT_PASSWORD", message="Current password is incorrect."
        )
    if blockers := _blockers(session, user):
        raise ConflictError(
            code="ACCOUNT_CLOSURE_BLOCKED",
            message="Empty your salary account and wallets and wait for pending payouts first.",
            details={"blockers": blockers},
        )

    now = datetime.now(UTC)
    user.status = CLOSED_STATUS
    # Paused, not deleted: nothing may split by itself, even if the account is later reopened.
    session.execute(
        update(SplitRule)
        .where(SplitRule.user_id == user.id, SplitRule.status == "active")
        .values(status="paused")
    )
    # Lock first so an in-flight rotation commits before the update takes its snapshot.
    active_tokens = (RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    session.execute(select(RefreshToken.id).where(*active_tokens).with_for_update())
    session.execute(update(RefreshToken).where(*active_tokens).values(revoked_at=now))
    session.execute(
        update(OneTimeToken)
        .where(OneTimeToken.user_id == user.id, OneTimeToken.used_at.is_(None))
        .values(used_at=now)
    )
    audit_service.record(
        session,
        action="account.closed",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    money_events.account_closed(session, user=user, closed_at=now)
    session.commit()
    return CloseAccountResponse(
        message="Your account is closed. Your financial records are kept.", closed_at=now
    )
