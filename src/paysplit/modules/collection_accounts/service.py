"""Two-phase Salary Collection Account provisioning & retrieval (AD-2, AD-9, E02-REQ-05)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from paysplit.adapters.payment.port import PaymentProvider, PaymentProviderError
from paysplit.adapters.payment.simulator import SIMULATOR_PROVIDER
from paysplit.common.errors import AppError, ConflictError, NotFoundError, ServiceUnavailableError
from paysplit.common.logging import scrub_string
from paysplit.core.ledger_rules import AccountType
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.collection_accounts.schemas import (
    SalaryAccountResponse,
    SalaryBalanceResponse,
)
from paysplit.modules.kyc import service as kyc_service
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.users.models import UserProfile

# One attempt makes at most four provider calls, so a `pending` account this old has none in flight.
PENDING_STALE_AFTER = timedelta(minutes=10)


def _is_stale_pending(acct: CollectionAccount) -> bool:
    """True when an attempt was abandoned and nothing is stored that the provider answered.

    A pending account with a `provider_account_id` got an answer PaySplit could not use (its
    number already belongs to another user); that one needs support, not another attempt.
    """
    return (
        acct.status == "pending"
        and acct.provider_account_id is None
        and acct.updated_at < datetime.now(UTC) - PENDING_STALE_AFTER
    )


def _to_response(acct: CollectionAccount) -> SalaryAccountResponse:
    return SalaryAccountResponse(
        id=acct.id,
        status=acct.status,
        provider=acct.provider,
        account_number=acct.account_number,
        bank_name=acct.bank_name,
        account_name=acct.account_name,
        currency=acct.currency,
        ledger_account_id=acct.ledger_account_id,
        last_error=acct.last_error,
        retry_allowed=acct.status == "failed" or _is_stale_pending(acct),
        created_at=acct.created_at,
        updated_at=acct.updated_at,
    )


def provision_collection_account(
    session_factory: sessionmaker[Session],
    *,
    payment_provider: PaymentProvider,
    user: User,
    ip_address: str | None = None,
) -> tuple[SalaryAccountResponse, bool]:
    """Provision a Paystack virtual account in two lock-free transactions (AD-2, AD-9).

    Used by the API and by the job queued on KYC approval. A `pending` account is taken over
    once it is stale: the Paystack adapter reads back an assigned account before assigning one,
    so the new attempt cannot open a second account.

    Returns (SalaryAccountResponse, created) where created=True maps to HTTP 201 and
    created=False maps to HTTP 200 when an active account already exists.
    """
    with session_factory() as session:
        # Serialize provisioning before there is a collection-account row to lock: the queued
        # job and the user's own request can arrive together.
        session.execute(select(User.id).where(User.id == user.id).with_for_update()).one()

        kyc_service.assert_kyc_approved(
            session,
            user,
            action="provision_collection_account",
        )

        existing = session.scalars(
            select(CollectionAccount).where(CollectionAccount.user_id == user.id).with_for_update()
        ).first()

        if existing is not None and existing.status == "active":
            return _to_response(existing), False
        if (
            existing is not None
            and existing.status == "pending"
            and not _is_stale_pending(existing)
        ):
            if existing.last_error:
                raise ConflictError(
                    code="PROVISIONING_OUTCOME_UNKNOWN",
                    message=existing.last_error,
                )
            raise ConflictError(
                code="PROVISIONING_IN_PROGRESS",
                message="Salary collection account provisioning is already in progress.",
            )

        if payment_provider.provider_name == SIMULATOR_PROVIDER:
            if existing is not None and (
                existing.account_number is not None or existing.provider_account_id is not None
            ):
                return _to_response(existing), False
            return _provision_simulated(session, existing, payment_provider, user, ip_address)

        profile = session.scalars(select(UserProfile).where(UserProfile.user_id == user.id)).first()
        phone = profile.phone if profile is not None else None
        if existing is not None:
            existing.provider = payment_provider.provider_name
            existing.status = "pending"
            existing.last_error = None
            # Restarts the staleness clock even when no other column changes.
            existing.updated_at = func.now()
            session.commit()
            account_id = existing.id
        else:
            salary_ledger = ledger_service.create_user_ledger_account(
                session,
                user.id,
                AccountType.SALARY,
                currency="NGN",
            )
            acct = CollectionAccount(
                user_id=user.id,
                ledger_account_id=salary_ledger.id,
                provider=payment_provider.provider_name,
                currency="NGN",
                status="pending",
            )
            session.add(acct)
            try:
                session.commit()
                account_id = acct.id
            except IntegrityError as exc:
                session.rollback()
                raced = session.scalars(
                    select(CollectionAccount).where(CollectionAccount.user_id == user.id)
                ).first()
                if raced is not None and raced.status == "active":
                    return _to_response(raced), False
                raise ConflictError(
                    code="PROVISIONING_IN_PROGRESS",
                    message="Salary collection account provisioning is already in progress.",
                ) from exc

        user_id = user.id
        user_role = user.role
        email = user.email
        first_name = user.first_name
        last_name = user.last_name

    try:
        result = payment_provider.create_virtual_account(
            user_id=str(user_id),
            email=email,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            account_reference=f"paysplit-salary-{account_id.hex}",
        )
    except PaymentProviderError as exc:
        uncertain = exc.code == "PROVISIONING_OUTCOME_UNKNOWN"
        scrubbed = scrub_string(exc.message)[:1000]
        with session_factory() as session:
            acct_row = session.get(CollectionAccount, account_id)
            if acct_row is not None and acct_row.status == "pending":
                if not uncertain:
                    acct_row.status = "failed"
                acct_row.last_error = scrubbed
                audit_service.record(
                    session,
                    action=(
                        "collection_account.provision_unconfirmed"
                        if uncertain
                        else "collection_account.provision_failed"
                    ),
                    actor_user_id=user_id,
                    actor_role=user_role,
                    target_type="collection_account",
                    target_id=str(acct_row.id),
                    ip_address=ip_address,
                    metadata={
                        "provider": payment_provider.provider_name,
                        "error_code": exc.code,
                    },
                )
                session.commit()
        if uncertain:
            raise ConflictError(code=exc.code, message=scrubbed) from exc
        raise AppError(
            status_code=502,
            code="PAYMENT_PROVIDER_ERROR",
            message=exc.message,
            details={"next_step": "retry_provision"},
        ) from exc

    with session_factory() as session:
        acct_row = session.scalars(
            select(CollectionAccount).where(CollectionAccount.id == account_id).with_for_update()
        ).first()
        if acct_row is None:
            raise NotFoundError(
                code="COLLECTION_ACCOUNT_NOT_FOUND",
                message="Collection account record not found.",
            )
        if acct_row.status == "active":
            # A slower, superseded attempt: the account is already recorded.
            return _to_response(acct_row), False
        acct_row.provider = result.provider
        acct_row.provider_customer_id = result.provider_customer_id
        acct_row.provider_account_id = result.provider_account_id
        acct_row.account_number = result.account_number
        acct_row.bank_name = result.bank_name
        acct_row.account_name = result.account_name
        acct_row.currency = result.currency
        acct_row.status = "active"
        acct_row.last_error = None
        audit_service.record(
            session,
            action="collection_account.provisioned",
            actor_user_id=user_id,
            actor_role=user_role,
            target_type="collection_account",
            target_id=str(acct_row.id),
            ip_address=ip_address,
            metadata={
                "provider": result.provider,
                "bank_name": result.bank_name,
                "account_last4": result.account_number[-4:],
                "currency": result.currency,
            },
        )
        try:
            session.commit()
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint != "uq_collection_accounts_account_number":
                raise
            session.rollback()
            message = (
                "The payment provider returned an account number already assigned in PaySplit. "
                "Contact support before trying again."
            )
            pending = session.get(CollectionAccount, account_id, with_for_update=True)
            if pending is not None and pending.status == "pending":
                pending.provider_account_id = result.provider_account_id
                pending.last_error = message
                audit_service.record(
                    session,
                    action="collection_account.provision_unconfirmed",
                    actor_user_id=user_id,
                    actor_role=user_role,
                    target_type="collection_account",
                    target_id=str(account_id),
                    ip_address=ip_address,
                    metadata={"provider": result.provider, "error_code": "ACCOUNT_NUMBER_CONFLICT"},
                )
                session.commit()
            raise ConflictError(code="PROVISIONING_OUTCOME_UNKNOWN", message=message) from None
        session.refresh(acct_row)
        return _to_response(acct_row), True


def _provision_simulated(
    session: Session,
    existing: CollectionAccount | None,
    provider: PaymentProvider,
    user: User,
    ip_address: str | None,
) -> tuple[SalaryAccountResponse, bool]:
    account = existing
    if account is None:
        ledger = ledger_service.create_user_ledger_account(
            session, user.id, AccountType.SALARY, currency="NGN"
        )
        account = CollectionAccount(user_id=user.id, ledger_account_id=ledger.id)
    for _ in range(12):
        result = provider.create_virtual_account(
            user_id=str(user.id),
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
        )
        try:
            with session.begin_nested():
                account.provider = result.provider
                account.provider_account_id = result.provider_account_id
                account.provider_customer_id = None
                account.account_number = result.account_number
                account.account_name = result.account_name
                account.bank_name = result.bank_name
                account.currency = result.currency
                account.status = "active"
                account.last_error = None
                session.add(account)
                session.flush()
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint != "uq_collection_accounts_account_number":
                raise
            continue
        audit_service.record(
            session,
            action="collection_account.provisioned",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="collection_account",
            target_id=str(account.id),
            ip_address=ip_address,
            metadata={"provider": result.provider, "account_last4": result.account_number[-4:]},
        )
        session.commit()
        return _to_response(account), True
    raise ServiceUnavailableError(
        code="SIMULATOR_ACCOUNT_UNAVAILABLE",
        message="Could not assign a simulated account number. Try again.",
    )


def get_salary_balance(session: Session, *, user: User) -> SalaryBalanceResponse:
    """Return the authenticated user's ledger-backed salary balance or raise 404."""
    acct = session.scalars(
        select(CollectionAccount).where(CollectionAccount.user_id == user.id)
    ).first()
    if acct is None:
        raise NotFoundError(
            code="COLLECTION_ACCOUNT_NOT_FOUND",
            message="No salary collection account has been provisioned.",
        )
    return SalaryBalanceResponse(
        ledger_account_id=acct.ledger_account_id,
        currency=acct.currency,
        balance_kobo=ledger_service.get_account_balance(session, acct.ledger_account_id),
    )


def get_collection_account(session: Session, *, user: User) -> SalaryAccountResponse:
    """Return the authenticated user's Salary Collection Account or raise 404."""
    acct = session.scalars(
        select(CollectionAccount).where(CollectionAccount.user_id == user.id)
    ).first()
    if acct is None:
        raise NotFoundError(
            code="COLLECTION_ACCOUNT_NOT_FOUND",
            message="No salary collection account has been provisioned.",
        )
    return _to_response(acct)
