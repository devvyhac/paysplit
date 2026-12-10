"""Split previews and idempotent execution.

Each salary payment is split on its own, oldest first: fixed rules apply once per payment and
percentages are a share of that payment. When none is unsplit and the owner confirms a preview,
a run covers the balance left in the salary account (``salary_payment_id`` is then NULL).
Runs recorded before payments were split one by one may cover several of them.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.orm import Session

from paysplit.common.config import get_settings
from paysplit.common.errors import ConflictError, ForbiddenError, NotFoundError
from paysplit.core.kyc_types import RestrictedActionKind
from paysplit.core.ledger_rules import plan_wallet_allocation
from paysplit.core.money import Money
from paysplit.core.split_engine import SpendLimits, SplitRuleInput, plan_split
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc import service as kyc_service
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from paysplit.modules.notifications import money_events
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import (
    BeneficiaryTransfer,
    FundingMode,
    SplitExecution,
    SplitExecutionItem,
    SplitExecutionPayment,
)
from paysplit.modules.splits.transfers import reserve_beneficiary, sent_account
from paysplit.modules.wallets.models import Wallet


def _older_payment_first() -> ConflictError:
    return ConflictError(
        code="OLDER_PAYMENT_FIRST",
        message="An older salary payment is waiting to be split. Preview again to split it first.",
    )


def _payment(
    session: Session, payment_id: UUID, *, owner_id: UUID | None, lock: bool
) -> SalaryPayment:
    stmt = select(SalaryPayment).where(SalaryPayment.id == payment_id)
    if owner_id is not None:
        stmt = stmt.where(SalaryPayment.user_id == owner_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    payment = session.scalar(stmt)
    if payment is None or payment.user_id is None:
        raise NotFoundError(code="SALARY_PAYMENT_NOT_FOUND", message="Salary payment not found.")
    return payment


def _paystack_payouts_configured() -> bool:
    settings = get_settings()
    return settings.PAYMENT_PROVIDER == "paystack" and bool(settings.PAYSTACK_SECRET_KEY)


def _database_funding_mode(session: Session) -> str:
    row = session.get(FundingMode, 1)
    if row is None or row.mode not in {"simulator", "verified_funds"}:
        raise ConflictError(
            code="FUNDING_MODE_MISMATCH",
            message="The database funding mode is missing or invalid.",
        )
    return row.mode


def _verify_salary_credit(session: Session, payment: SalaryPayment) -> None:
    """Require the payment's persisted, matching salary ledger credit as authority."""
    account = session.get(CollectionAccount, payment.collection_account_id)
    valid = bool(
        account
        and account.user_id == payment.user_id
        and account.currency == payment.currency
        and session.scalar(
            select(LedgerEntry.id).where(
                LedgerEntry.transaction_id == payment.ledger_transaction_id,
                LedgerEntry.account_id == account.ledger_account_id,
                LedgerEntry.signed_amount == payment.amount_kobo,
                LedgerEntry.currency == payment.currency,
            )
        )
    )
    if not valid:
        raise ConflictError(
            code="UNCONFIRMED_PAYMENT",
            message="The payment does not have its matching posted salary credit.",
        )


def _inputs(
    session: Session, payment: SalaryPayment, *, total_kobo: int, lock: bool = False
) -> tuple[list[SplitRuleInput], dict[UUID, tuple[SplitRule, Any]], int, list[str]]:
    account = session.get(CollectionAccount, payment.collection_account_id)
    if account is None or account.user_id != payment.user_id:
        return [], {}, 0, ["ACCOUNT_INACTIVE"]
    return _account_inputs(session, account, total_kobo=total_kobo, lock=lock)


def _account_inputs(
    session: Session, account: CollectionAccount, *, total_kobo: int, lock: bool = False
) -> tuple[list[SplitRuleInput], dict[UUID, tuple[SplitRule, Any]], int, list[str]]:
    balance = ledger_service.get_account_balance(session, account.ledger_account_id)
    account_blockers = [] if account.status == "active" else ["ACCOUNT_INACTIVE"]
    rules_stmt = (
        select(SplitRule)
        .where(SplitRule.user_id == account.user_id, SplitRule.status == "active")
        .order_by(SplitRule.priority, SplitRule.created_at, SplitRule.id)
    )
    if lock:
        rules_stmt = rules_stmt.with_for_update()
    rules = list(session.scalars(rules_stmt))
    inputs: list[SplitRuleInput] = []
    records: dict[UUID, tuple[SplitRule, Any]] = {}
    for rule in rules:
        destination = session.get(
            Wallet if rule.destination_type == "wallet" else Beneficiary,
            rule.wallet_id if rule.destination_type == "wallet" else rule.beneficiary_id,
        )
        if lock and destination is not None:
            destination = session.scalar(
                select(type(destination))
                .where(type(destination).id == destination.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        available = bool(destination and destination.user_id == account.user_id)
        if rule.destination_type == "wallet":
            available = available and destination.archived_at is None
        else:
            available = available and destination.removed_at is None
        dest_id = rule.wallet_id if rule.destination_type == "wallet" else rule.beneficiary_id
        assert dest_id is not None
        normalized = SplitRuleInput(
            id=rule.id,
            name=rule.name,
            destination_type=rule.destination_type,
            destination_id=dest_id,
            method=rule.method,
            value=rule.value,
            priority=rule.priority,
            created_at=rule.created_at,
            destination_available=available,
        )
        inputs.append(normalized)
        records[rule.id] = (rule, destination)
    return inputs, records, min(total_kobo, max(0, balance)), account_blockers


def execution_for_payment(session: Session, payment_id: UUID) -> SplitExecution | None:
    """The run that consumed this salary payment, if any."""
    return session.scalar(
        select(SplitExecution)
        .outerjoin(SplitExecutionPayment, SplitExecutionPayment.execution_id == SplitExecution.id)
        .where(
            (SplitExecutionPayment.salary_payment_id == payment_id)
            | (SplitExecution.salary_payment_id == payment_id)
        )
        .limit(1)
    )


def _unsplit() -> tuple[ColumnElement[bool], ...]:
    """What makes a salary payment confirmed and not yet consumed by any run."""
    return (
        SalaryPayment.status == "credited",
        SalaryPayment.ledger_transaction_id.is_not(None),
        SalaryPayment.id.not_in(select(SplitExecutionPayment.salary_payment_id)),
        # Balance runs have no payment: a NULL inside NOT IN would match no row at all.
        SalaryPayment.id.not_in(
            select(SplitExecution.salary_payment_id).where(
                SplitExecution.salary_payment_id.is_not(None)
            )
        ),
    )


def payments_ready_to_split(session: Session) -> list[SalaryPayment]:
    """The oldest waiting payment of every owner an automatic run can split now.

    Ready means an active user with approved KYC, an active salary account and at least one
    active rule. ``execute_split`` checks all of it again under locks.
    """
    rows = session.execute(
        select(SalaryPayment, User)
        .join(User, User.id == SalaryPayment.user_id)
        .join(CollectionAccount, CollectionAccount.id == SalaryPayment.collection_account_id)
        .where(
            *_unsplit(),
            SalaryPayment.funding_provenance.in_(_splittable_provenances(session)),
            User.status == "active",
            CollectionAccount.user_id == User.id,
            CollectionAccount.status == "active",
            exists().where(SplitRule.user_id == User.id, SplitRule.status == "active"),
        )
        .order_by(SalaryPayment.user_id, SalaryPayment.paid_at, SalaryPayment.id)
    ).all()
    oldest: dict[UUID, tuple[SalaryPayment, User]] = {}
    for payment, user in rows:
        oldest.setdefault(user.id, (payment, user))
    ready = []
    for payment, user in oldest.values():
        try:
            kyc_service.assert_kyc_approved(session, user, action="split_execution")
        except ForbiddenError:
            continue
        ready.append(payment)
    return ready


def _unsplit_payments(
    session: Session, user_id: UUID, *, provenances: tuple[str, ...] | None, lock: bool
) -> list[SalaryPayment]:
    """Credited, posted salary payments no run has consumed yet, oldest first."""
    stmt = (
        select(SalaryPayment)
        .where(SalaryPayment.user_id == user_id, *_unsplit())
        .order_by(SalaryPayment.paid_at, SalaryPayment.id)
    )
    if provenances is not None:
        stmt = stmt.where(SalaryPayment.funding_provenance.in_(provenances))
    if lock:
        stmt = stmt.with_for_update()
    return list(session.scalars(stmt))


def _usage(
    session: Session,
    user_id: UUID,
    now: datetime,
    *,
    exclude_transfer_id: UUID | None = None,
) -> tuple[int, int]:
    local_now = now.astimezone(ZoneInfo("Africa/Lagos"))
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(
        UTC
    )
    rows = session.execute(
        select(LedgerTransaction.created_at, LedgerEntry.signed_amount)
        .join(LedgerEntry, LedgerEntry.transaction_id == LedgerTransaction.id)
        .where(
            LedgerTransaction.event_type.in_(("wallet_allocation", "wallet_to_salary")),
            LedgerTransaction.metadata_json["user_id"].as_string() == str(user_id),
        )
    ).all()
    daily = sum(-amount for at, amount in rows if at >= day_start and amount < 0)
    monthly = sum(-amount for at, amount in rows if at >= month_start and amount < 0)
    transfer_stmt = select(BeneficiaryTransfer).where(
        BeneficiaryTransfer.user_id == user_id,
        BeneficiaryTransfer.status.in_(("pending", "processing", "success", "reversed")),
    )
    if exclude_transfer_id is not None:
        transfer_stmt = transfer_stmt.where(BeneficiaryTransfer.id != exclude_transfer_id)
    transfers = session.scalars(transfer_stmt).all()
    for transfer in transfers:
        if transfer.status in {"pending", "processing"}:
            # Outstanding obligations count across window boundaries until resolved.
            daily += transfer.amount_kobo
            monthly += transfer.amount_kobo
        elif transfer.succeeded_at is not None:
            # Success and post-success reversal retain gross spend in settlement windows.
            if transfer.succeeded_at >= day_start:
                daily += transfer.amount_kobo
            if transfer.succeeded_at >= month_start:
                monthly += transfer.amount_kobo
    return daily, monthly


def _spend_limits(session: Session, user: User, now: datetime) -> SpendLimits | None:
    """What the owner's tier still allows, or None when they may not disburse at all.

    Callers refuse or block an ineligible owner themselves.
    """
    try:
        verification = kyc_service.assert_kyc_approved(session, user, action="split_execution")
    except ForbiddenError:
        return None
    limit = kyc_service.tier_limit(session, verification.tier)
    if limit is None:
        return SpendLimits(0, 0, 0)
    daily, monthly = _usage(session, user.id, now)
    return SpendLimits(
        per_transfer_cap_kobo=limit.per_transfer_cap_kobo,
        daily_remaining_kobo=limit.daily_cap_kobo - daily,
        monthly_remaining_kobo=limit.monthly_cap_kobo - monthly,
    )


def _gate_blockers(session: Session, user: User, amount: int) -> list[str]:
    blockers: list[str] = []
    if user.status != "active":
        blockers.append("ACCOUNT_INACTIVE")
    try:
        kyc_service.assert_kyc_approved(session, user, action="split_execution")
    except ForbiddenError as exc:
        if exc.code not in blockers:
            blockers.append(exc.code)
    return blockers


def _describe_destination(
    session: Session, destination_type: str, destination: Any
) -> dict[str, Any]:
    """Display data for a rule's destination: names, bank details and live wallet balance."""
    if destination is None:
        return {
            "destination_name": None,
            "destination_detail": None,
            "destination_balance_kobo": None,
        }
    if destination_type == "wallet":
        return {
            "destination_name": destination.name,
            "destination_detail": destination.category,
            "destination_balance_kobo": ledger_service.get_account_balance(
                session, destination.ledger_account_id
            ),
        }
    return {
        "destination_name": destination.name,
        "destination_detail": _bank_detail(destination.bank_name, destination.account_last4),
        "destination_balance_kobo": None,
    }


def _bank_detail(bank_name: str, account_last4: str) -> str:
    return f"{bank_name} ••••{account_last4}"


def _serialize(
    session: Session, plan: Any, records: dict[UUID, tuple[SplitRule, Any]]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for i, d in enumerate(plan.items, 1):
        rule, destination = records[d.rule.id]
        info = _describe_destination(session, d.rule.destination_type, destination)
        balance = info["destination_balance_kobo"]
        items.append(
            {
                "ordinal": i,
                "rule_id": d.rule.id,
                "rule_name": rule.name,
                "method": rule.method,
                "rule_value": rule.value,
                "destination_type": d.rule.destination_type,
                "destination_id": d.rule.destination_id,
                "requested_kobo": d.requested_kobo,
                "available_before_kobo": d.available_before_kobo,
                "allocated_kobo": d.allocated_kobo,
                "status": d.status,
                "reason": d.reason,
                **info,
                "destination_balance_after_kobo": None
                if balance is None
                else balance + d.allocated_kobo,
            }
        )
    return items


def _salary_balance(session: Session, payment: SalaryPayment) -> int:
    account = session.get(CollectionAccount, payment.collection_account_id)
    if account is None:
        return 0
    return max(0, ledger_service.get_account_balance(session, account.ledger_account_id))


def _owner_account(session: Session, user_id: UUID) -> CollectionAccount | None:
    return session.scalar(select(CollectionAccount).where(CollectionAccount.user_id == user_id))


def _expected_provenance(session: Session) -> str:
    return "simulated" if _database_funding_mode(session) == "simulator" else "provider_verified"


def _splittable_provenances(session: Session) -> tuple[str, ...]:
    """Salary this process may split: the database's own kind, plus admin test pay-ins.

    A verified-funds database also splits simulated salary where Paystack test pay-ins are
    allowed. The run's payouts go to Paystack like any other; the worker refuses to send
    them with anything but a test key.
    """
    expected = _expected_provenance(session)
    if expected == "provider_verified" and get_settings().test_pay_in_provider == "paystack":
        return (expected, "simulated")
    return (expected,)


def holds_test_money(session: Session, user_id: UUID) -> bool:
    """Whether the user was ever credited by a pay-in that moved no real money.

    Ledger balances are not tracked per pay-in, so this never expires.
    """
    return (
        session.scalar(
            select(SalaryPayment.id)
            .where(
                SalaryPayment.user_id == user_id,
                SalaryPayment.funding_provenance == "simulated",
            )
            .limit(1)
        )
        is not None
    )


def _pays_beneficiaries(plan: Any) -> bool:
    return any(
        d.rule.destination_type == "beneficiary" and d.allocated_kobo > 0 for d in plan.items
    )


def _plan_token(
    session: Session,
    account: CollectionAccount,
    balance: int,
    rules: list[SplitRuleInput],
    records: dict[UUID, tuple[SplitRule, Any]],
) -> str:
    """Fingerprint of everything a balance run depends on, as shown in its preview.

    The entry count only grows, so a token stops matching after any movement on the salary
    account, even one that brings the balance back to the same figure.
    """
    movements = session.scalar(
        select(func.count())
        .select_from(LedgerEntry)
        .where(LedgerEntry.account_id == account.ledger_account_id)
    )
    state: list[Any] = [str(account.id), balance, movements]
    for rule in rules:
        destination = records[rule.id][1]
        state.append(
            [
                str(rule.id),
                rule.destination_type,
                str(rule.destination_id),
                rule.method,
                rule.value,
                rule.priority,
                rule.destination_available,
                getattr(destination, "bank_code", None),
                getattr(destination, "account_number_encrypted", None),
            ]
        )
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


def _preview_balance(session: Session, user: User) -> dict[str, Any]:
    """Advisory plan over what is left in the salary account once all salary has been split."""
    account = _owner_account(session, user.id)
    balance = (
        ledger_service.get_account_balance(session, account.ledger_account_id) if account else 0
    )
    if account is None or balance <= 0:
        raise ConflictError(
            code="NO_UNSPLIT_PAYMENT",
            message="There is no unsplit salary and nothing left in your salary account.",
        )
    rules, records, available, blockers = _account_inputs(session, account, total_kobo=balance)
    blockers.extend(_gate_blockers(session, user, available))
    plan = plan_split(balance, available, rules, _spend_limits(session, user, datetime.now(UTC)))
    # A balance run that pays nothing would change nothing, so it is refused, not recorded.
    if not any(decision.allocated_kobo > 0 for decision in plan.items):
        blockers.append("NO_ALLOCATIONS")
    result = _preview_result(session, plan, records, blockers, _expected_provenance(session))
    return result | {
        "source": "balance",
        "salary_payment_id": None,
        "plan_token": _plan_token(session, account, balance, rules, records),
        "currency": account.currency,
        "payment_count": 0,
        "base_amount_kobo": balance,
        "available_amount_kobo": available,
        "salary_balance_kobo": balance,
    }


def _preview_result(
    session: Session,
    plan: Any,
    records: dict[UUID, tuple[SplitRule, Any]],
    blockers: list[str],
    provenance: str,
) -> dict[str, Any]:
    """The items, remainder and blockers common to both kinds of preview."""
    if (
        provenance == "provider_verified"
        and not _paystack_payouts_configured()
        and _pays_beneficiaries(plan)
    ):
        blockers.append("PAYOUT_PROVIDER_UNAVAILABLE")
    return {
        "remaining_kobo": plan.remaining_kobo,
        "items": _serialize(session, plan, records),
        "blockers": sorted(set(blockers)),
    }


def preview_split(
    session: Session, *, owner_id: UUID, payment_id: UUID | None = None
) -> dict[str, Any]:
    """Advisory plan for the oldest unsplit salary payment, or over the leftover balance."""
    if payment_id is not None:
        payment = _payment(session, payment_id, owner_id=owner_id, lock=False)
        if payment.status != "credited" or payment.ledger_transaction_id is None:
            raise ConflictError(
                code="UNCONFIRMED_PAYMENT", message="Only confirmed salary payments can be split."
            )
        if execution_for_payment(session, payment.id) is not None:
            raise ConflictError(
                code="ALREADY_EXECUTED", message="This payment already has a split execution."
            )
    user = session.get(User, owner_id)
    if user is None:
        raise NotFoundError(code="USER_NOT_FOUND", message="User not found.")
    expected_provenance = _expected_provenance(session)
    candidates = _unsplit_payments(session, owner_id, provenances=None, lock=False)
    if payment_id is not None and payment_id not in {p.id for p in candidates}:
        raise ConflictError(
            code="UNCONFIRMED_PAYMENT", message="Only confirmed salary payments can be split."
        )
    if not candidates:
        return _preview_balance(session, user)
    blockers: list[str] = []
    splittable = _splittable_provenances(session)
    payments = [p for p in candidates if p.funding_provenance in splittable]
    if not payments:
        blockers.append("FUNDING_MODE_MISMATCH")
        payments = candidates
    payment = payments[0]
    if payment_id is not None and payment_id != payment.id:
        raise _older_payment_first()
    _verify_salary_credit(session, payment)
    base = payment.amount_kobo
    rules, records, available, account_blockers = _inputs(session, payment, total_kobo=base)
    blockers.extend(account_blockers)
    blockers.extend(_gate_blockers(session, user, available))
    plan = plan_split(base, available, rules, _spend_limits(session, user, datetime.now(UTC)))
    # With active rules, a run that can pay none of them is still recorded as skipped items.
    if not rules:
        blockers.append("NO_ALLOCATIONS")
    result = _preview_result(session, plan, records, blockers, expected_provenance)
    return result | {
        "source": "salary",
        "salary_payment_id": payment.id,
        "salary_paid_at": payment.paid_at,
        "currency": payment.currency,
        "payment_count": 1,
        "waiting_payment_count": len(payments) - 1,
        "base_amount_kobo": base,
        "available_amount_kobo": available,
        "salary_balance_kobo": _salary_balance(session, payment),
    }


def execute_split(
    session: Session,
    *,
    payment_id: UUID,
    trigger: Literal["automatic", "manual"],
    owner_id: UUID | None = None,
    idempotency_key: str | None = None,
    pii_encryption_key: str | None = None,
) -> SplitExecution | None:
    """Split salary payments one run each, or return None when automatic work is deferred.

    A manual run splits ``payment_id``, which must be the oldest unsplit one. An automatic run
    splits every unsplit payment, oldest first, and returns the triggering payment's run.
    """
    # Lock order everywhere: the user first, then payments. Locking the payment first let two
    # workers splitting two payments of one user deadlock.
    owner = _payment(session, payment_id, owner_id=owner_id, lock=False).user_id
    user = session.scalar(
        select(User)
        .where(User.id == owner)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise NotFoundError(code="USER_NOT_FOUND", message="User not found.")
    payment = _payment(session, payment_id, owner_id=owner_id, lock=True)

    def _already_run() -> SplitExecution | None:
        existing = execution_for_payment(session, payment.id)
        if existing is None:
            return None
        if trigger == "automatic":
            return existing
        if existing.user_id == owner_id and existing.idempotency_key == idempotency_key:
            return existing
        raise ConflictError(
            code="ALREADY_EXECUTED", message="This payment already has an execution."
        )

    if (existing := _already_run()) is not None:
        return existing
    if trigger == "manual" and idempotency_key:
        key_owner = session.scalar(
            select(SplitExecution).where(
                SplitExecution.user_id == owner_id,
                SplitExecution.idempotency_key == idempotency_key,
            )
        )
        if key_owner is not None:
            covered = execution_for_payment(session, payment.id)
            if covered is not None and covered.id == key_owner.id:
                return key_owner
            raise ConflictError(
                code="IDEMPOTENCY_CONFLICT", message="This key was used for another payment."
            )
    if payment.status != "credited" or payment.ledger_transaction_id is None:
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="UNCONFIRMED_PAYMENT", message="Only confirmed salary payments can be split."
        )
    expected_provenance = _expected_provenance(session)
    splittable = _splittable_provenances(session)
    if payment.funding_provenance not in splittable:
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="FUNDING_MODE_MISMATCH", message="Payment funding provenance is not executable."
        )
    payments = _unsplit_payments(session, user.id, provenances=splittable, lock=True)
    if payment.id not in {p.id for p in payments}:
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="UNCONFIRMED_PAYMENT", message="Only confirmed salary payments can be split."
        )
    if trigger == "manual":
        if payment.id != payments[0].id:
            raise _older_payment_first()
        payments = [payment]

    triggered: SplitExecution | None = None
    for current in payments:
        _verify_salary_credit(session, current)
        base = current.amount_kobo
        rules, records, available, readiness = _inputs(session, current, total_kobo=base, lock=True)
        if readiness:
            if trigger == "automatic":
                break
            raise ForbiddenError(code=readiness[0], message="The salary account is not active.")
        try:
            kyc_service.assert_kyc_approved(
                session, user, action="split_execution", for_update=True
            )
        except ForbiddenError:
            if trigger == "automatic":
                break
            raise
        if not rules:
            if trigger == "automatic":
                break
            raise ConflictError(
                code="NO_ALLOCATIONS", message="No active split rules are available."
            )
        # Tier limits share a user-level serialization lock, including committed reserves.
        # Usage is re-read for every payment, so earlier runs in this loop count against them.
        now = datetime.now(UTC)
        plan = plan_split(base, available, rules, _spend_limits(session, user, now))
        if (
            expected_provenance == "provider_verified"
            and not _paystack_payouts_configured()
            and _pays_beneficiaries(plan)
        ):
            # Stop here rather than split a newer payment ahead of this one.
            if trigger == "automatic":
                break
            raise ConflictError(
                code="PAYOUT_PROVIDER_UNAVAILABLE",
                message="Paystack payouts are not configured for verified-funds mode.",
            )
        account = session.get(CollectionAccount, current.collection_account_id)
        assert account is not None
        execution = _record_execution(
            session,
            user=user,
            account=account,
            payment=current,
            plan=plan,
            records=records,
            base=base,
            available=available,
            trigger=trigger,
            provenance=expected_provenance,
            idempotency_key=idempotency_key,
            plan_token=None,
            pii_encryption_key=pii_encryption_key,
            now=now,
        )
        if current.id == payment.id:
            triggered = execution
    return triggered


def execute_balance_split(
    session: Session,
    *,
    owner_id: UUID,
    plan_token: str,
    idempotency_key: str,
    pii_encryption_key: str | None = None,
) -> SplitExecution:
    """Split the leftover salary-account balance exactly as the owner previewed it."""
    # The user lock serialises every run, retry and wallet move for this owner.
    user = session.scalar(
        select(User)
        .where(User.id == owner_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise NotFoundError(code="USER_NOT_FOUND", message="User not found.")
    existing = session.scalar(
        select(SplitExecution).where(
            SplitExecution.user_id == owner_id,
            SplitExecution.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if existing.plan_token == plan_token:
            return existing
        raise ConflictError(
            code="IDEMPOTENCY_CONFLICT", message="This key was used for another split."
        )
    stale = ConflictError(
        code="PREVIEW_STALE",
        message="Your balance, salary or rules changed since the preview. Preview again.",
    )
    account = _owner_account(session, owner_id)
    if account is None:
        raise stale
    # Salary credits lock this ledger account, so none can land between these checks and commit.
    balance = int(
        session.scalar(
            select(LedgerAccount.cached_balance)
            .where(LedgerAccount.id == account.ledger_account_id)
            .with_for_update()
        )
        or 0
    )
    if _unsplit_payments(session, owner_id, provenances=None, lock=False):
        raise stale
    rules, records, available, readiness = _account_inputs(
        session, account, total_kobo=balance, lock=True
    )
    if plan_token != _plan_token(session, account, balance, rules, records):
        raise stale
    if readiness:
        raise ForbiddenError(code=readiness[0], message="The salary account is not active.")
    kyc_service.assert_kyc_approved(session, user, action="split_execution", for_update=True)
    now = datetime.now(UTC)
    plan = plan_split(balance, available, rules, _spend_limits(session, user, now))
    if not any(d.allocated_kobo > 0 for d in plan.items):
        raise ConflictError(code="NO_ALLOCATIONS", message="No split rules can allocate funds.")
    provenance = _expected_provenance(session)
    if (
        provenance == "provider_verified"
        and not _paystack_payouts_configured()
        and _pays_beneficiaries(plan)
    ):
        raise ConflictError(
            code="PAYOUT_PROVIDER_UNAVAILABLE",
            message="Paystack payouts are not configured for verified-funds mode.",
        )
    return _record_execution(
        session,
        user=user,
        account=account,
        payment=None,
        plan=plan,
        records=records,
        base=balance,
        available=available,
        trigger="manual",
        provenance=provenance,
        idempotency_key=idempotency_key,
        plan_token=plan_token,
        pii_encryption_key=pii_encryption_key,
        now=now,
    )


def _destination_snapshot(destination_type: str, destination: Any) -> dict[str, Any]:
    """What history shows for an item however the destination is edited later."""
    snapshot = {
        "name": getattr(destination, "name", ""),
        "destination_type": destination_type,
        "category": getattr(destination, "category", None),
    }
    if destination_type == "beneficiary" and destination is not None:
        snapshot["bank_name"] = destination.bank_name
        snapshot["account_last4"] = destination.account_last4
    return snapshot


def _record_execution(
    session: Session,
    *,
    user: User,
    account: CollectionAccount,
    payment: SalaryPayment | None,
    plan: Any,
    records: dict[UUID, tuple[SplitRule, Any]],
    base: int,
    available: int,
    trigger: Literal["automatic", "manual"],
    provenance: str,
    idempotency_key: str | None,
    plan_token: str | None,
    pii_encryption_key: str | None,
    now: datetime,
) -> SplitExecution:
    """Persist a checked plan and move its money. No payment means a leftover-balance run."""
    source = {"salary_payment_id": str(payment.id)} if payment else {}
    successful_count = sum(1 for item in plan.items if item.allocated_kobo > 0)
    skipped_count = sum(1 for item in plan.items if item.allocated_kobo == 0)
    execution = SplitExecution(
        user_id=user.id,
        salary_payment_id=payment.id if payment else None,
        plan_token=plan_token,
        trigger=trigger,
        status=(
            "pending"
            if any(
                d.allocated_kobo and d.rule.destination_type == "beneficiary" for d in plan.items
            )
            else "failed"
            if not successful_count
            else "partially_completed"
            if skipped_count
            else "successful"
        ),
        completed_at=(
            None
            if any(
                d.allocated_kobo and d.rule.destination_type == "beneficiary" for d in plan.items
            )
            else now
        ),
        currency=account.currency,
        funding_provenance=provenance,
        base_amount_kobo=base,
        available_amount_kobo=available,
        remaining_kobo=plan.remaining_kobo,
        idempotency_key=idempotency_key if trigger == "manual" else None,
        # Not the transaction time: runs committed together must still list in payment order.
        created_at=now,
        started_at=now,
    )
    session.add(execution)
    session.flush()
    if payment:
        session.add(
            SplitExecutionPayment(
                salary_payment_id=payment.id,
                execution_id=execution.id,
                amount_kobo=payment.amount_kobo,
            )
        )
        session.flush()
    for ordinal, decision in enumerate(plan.items, 1):
        rule, destination = records[decision.rule.id]
        item = SplitExecutionItem(
            execution_id=execution.id,
            rule_id=rule.id,
            destination_type=rule.destination_type,
            destination_id=decision.rule.destination_id,
            ordinal=ordinal,
            requested_kobo=decision.requested_kobo,
            available_before_kobo=decision.available_before_kobo,
            allocated_kobo=decision.allocated_kobo,
            status=(
                "pending"
                if decision.allocated_kobo and rule.destination_type == "beneficiary"
                else "success"
                if decision.allocated_kobo
                else "skipped"
            ),
            reason=decision.reason,
            rule_snapshot={
                "name": rule.name,
                "method": rule.method,
                "value": rule.value,
                "priority": rule.priority,
            },
            destination_snapshot=_destination_snapshot(rule.destination_type, destination),
        )
        session.add(item)
        session.flush()
        if decision.allocated_kobo:
            if rule.destination_type == "wallet":
                assert isinstance(destination, Wallet)
                posting = ledger_service.post_plan(
                    session,
                    plan_wallet_allocation(
                        salary_account_id=account.ledger_account_id,
                        wallet_account_id=destination.ledger_account_id,
                        amount=Money(decision.allocated_kobo, account.currency),
                        execution_item_id=item.id,
                    ),
                    metadata={
                        "user_id": str(user.id),
                        **source,
                        "execution_id": str(execution.id),
                        "funding_provenance": provenance,
                    },
                )
                item.wallet_ledger_transaction_id = posting.id
            else:
                assert isinstance(destination, Beneficiary)
                reserve_beneficiary(
                    session,
                    execution=execution,
                    item=item,
                    beneficiary=destination,
                    salary_account=account,
                    encryption_key=pii_encryption_key,
                )
    audit_service.record(
        session,
        action="split.execution_created",
        actor_user_id=user.id,
        actor_role="system" if trigger == "automatic" else "user",
        target_type="split_execution",
        target_id=str(execution.id),
        metadata={
            "salary_payment_id": str(payment.id) if payment else None,
            "payment_count": 1 if payment else 0,
            "trigger": trigger,
            "funding_provenance": provenance,
        },
    )
    money_events.split_rules_skipped(session, user=user, execution=execution)
    money_events.split_completed(session, user=user, execution=execution)
    session.flush()
    return execution


def retry_failed_payouts(
    session: Session,
    *,
    execution_id: UUID,
    owner_id: UUID,
    pii_encryption_key: str | None = None,
) -> SplitExecution:
    """Send a run's failed or reversed beneficiary payouts again, all or none.

    Wallet allocations and successful or in-flight payouts are never touched, and neither
    are payouts whose rule has since been deleted. The new attempt uses the beneficiary's
    current bank details.
    """
    # Same lock order as execution and transfer outcomes: user first, then the run.
    # populate_existing: the request loaded this user before waiting for the lock.
    user = session.scalar(
        select(User)
        .where(User.id == owner_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    execution = session.scalar(
        select(SplitExecution)
        .where(SplitExecution.id == execution_id, SplitExecution.user_id == owner_id)
        .with_for_update()
    )
    if user is None or execution is None:
        raise NotFoundError(code="SPLIT_EXECUTION_NOT_FOUND", message="Split run not found.")
    items = list(
        session.scalars(
            select(SplitExecutionItem)
            .join(SplitRule, SplitRule.id == SplitExecutionItem.rule_id)
            .where(
                SplitRule.status != "deleted",
                SplitExecutionItem.execution_id == execution.id,
                SplitExecutionItem.destination_type == "beneficiary",
                SplitExecutionItem.status.in_(("failed", "reversed")),
            )
            .order_by(SplitExecutionItem.ordinal)
            .with_for_update()
        )
    )
    if not items:
        raise ConflictError(
            code="NOTHING_TO_RETRY", message="This split run has no failed payouts to retry."
        )
    mode = _database_funding_mode(session)
    if execution.funding_provenance != (
        "simulated" if mode == "simulator" else "provider_verified"
    ):
        raise ConflictError(
            code="FUNDING_MODE_MISMATCH", message="Payment funding provenance is not executable."
        )
    if mode == "verified_funds" and not _paystack_payouts_configured():
        raise ConflictError(
            code="PAYOUT_PROVIDER_UNAVAILABLE",
            message="Paystack payouts are not configured for verified-funds mode.",
        )
    if user.status != "active":
        raise ForbiddenError(code="ACCOUNT_INACTIVE", message="The account is not active.")
    kyc_service.assert_kyc_approved(session, user, action="beneficiary_payout", for_update=True)
    account = _owner_account(session, owner_id)
    if account is None or account.status != "active":
        raise ForbiddenError(code="ACCOUNT_INACTIVE", message="The salary account is not active.")

    beneficiaries: list[Beneficiary] = []
    for item in items:
        beneficiary = session.scalar(
            select(Beneficiary)
            .where(Beneficiary.id == item.destination_id, Beneficiary.user_id == owner_id)
            .with_for_update()
        )
        if beneficiary is None or beneficiary.removed_at is not None:
            raise ConflictError(
                code="BENEFICIARY_REMOVED",
                message="A beneficiary on this run was removed, so its payout cannot be retried.",
            )
        beneficiaries.append(beneficiary)
    total = sum(item.allocated_kobo for item in items)
    if total > ledger_service.get_account_balance(session, account.ledger_account_id):
        raise ConflictError(
            code="INSUFFICIENT_BALANCE",
            message="Your salary account balance is too low to retry these payouts.",
        )
    daily, monthly = _usage(session, user.id, datetime.now(UTC))
    for item in items:
        kyc_service.assert_can_disburse(
            session,
            user,
            item.allocated_kobo,
            RestrictedActionKind.BENEFICIARY_PAYOUT,
            daily_spent_kobo=daily,
            monthly_spent_kobo=monthly,
            for_update=True,
        )
        daily += item.allocated_kobo
        monthly += item.allocated_kobo

    for item, beneficiary in zip(items, beneficiaries, strict=True):
        reserve_beneficiary(
            session,
            execution=execution,
            item=item,
            beneficiary=beneficiary,
            salary_account=account,
            encryption_key=pii_encryption_key,
        )
    execution.status = "pending"
    execution.completed_at = None
    audit_service.record(
        session,
        action="split.payouts_retried",
        actor_user_id=user.id,
        actor_role="user",
        target_type="split_execution",
        target_id=str(execution.id),
        metadata={"payout_count": len(items), "amount_kobo": total},
    )
    session.flush()
    return execution


def _source(execution: SplitExecution) -> str:
    return "salary" if execution.salary_payment_id else "balance"


def _latest_transfers(
    session: Session, items: list[SplitExecutionItem]
) -> dict[UUID, BeneficiaryTransfer]:
    # Oldest first, so each item keeps its newest attempt.
    return {
        transfer.execution_item_id: transfer
        for transfer in session.scalars(
            select(BeneficiaryTransfer)
            .where(BeneficiaryTransfer.execution_item_id.in_([i.id for i in items]))
            .order_by(BeneficiaryTransfer.reserved_at)
        )
    }


def _transaction_id(item: SplitExecutionItem, transfer: BeneficiaryTransfer | None) -> str | None:
    """The item's entry in /transactions; none for a skipped rule."""
    if item.status == "skipped":
        return None
    if item.destination_type == "wallet":
        return f"allocation-{item.id}"
    return f"transfer-{transfer.id if transfer else item.id}"


def execution_response(
    session: Session, execution: SplitExecution, *, pii_encryption_key: str | None = None
) -> dict[str, Any]:
    items = list(
        session.scalars(
            select(SplitExecutionItem)
            .where(SplitExecutionItem.execution_id == execution.id)
            .order_by(SplitExecutionItem.ordinal)
        )
    )
    latest = _latest_transfers(session, items)
    out: list[dict[str, Any]] = []
    for i in items:
        destination = session.get(
            Wallet if i.destination_type == "wallet" else Beneficiary, i.destination_id
        )
        info = _describe_destination(session, i.destination_type, destination)
        rule = session.get(SplitRule, i.rule_id)
        # Names and account numbers are the run's own, not what the destination says today.
        snapshot = i.destination_snapshot or {}
        info["destination_name"] = snapshot.get("name") or info["destination_name"]
        transfer = latest.get(i.id)
        if i.destination_type == "beneficiary":
            account_sent = (
                (sent_account(transfer, pii_encryption_key) or {}) if transfer else snapshot
            )
            info["destination_detail"] = (
                _bank_detail(account_sent["bank_name"], account_sent["account_last4"])
                if "bank_name" in account_sent
                else None
            )
        out.append(
            {
                "ordinal": i.ordinal,
                "rule_id": i.rule_id,
                "rule_name": (i.rule_snapshot or {}).get("name"),
                "method": (i.rule_snapshot or {}).get("method"),
                "rule_value": (i.rule_snapshot or {}).get("value"),
                "destination_type": i.destination_type,
                "destination_id": i.destination_id,
                "requested_kobo": i.requested_kobo,
                "available_before_kobo": i.available_before_kobo,
                "allocated_kobo": i.allocated_kobo,
                "status": i.status,
                "reason": i.reason,
                "retryable": i.destination_type == "beneficiary"
                and i.status in ("failed", "reversed")
                and rule is not None
                and rule.status != "deleted",
                "transaction_id": _transaction_id(i, transfer),
                "receipt_available": i.status == "success",
                **info,
                # Executed wallet allocations are already in the live balance.
                "destination_balance_after_kobo": info["destination_balance_kobo"],
            }
        )
    account = _owner_account(session, execution.user_id)
    return {
        "source": _source(execution),
        "salary_payment_id": execution.salary_payment_id,
        "currency": execution.currency,
        "base_amount_kobo": execution.base_amount_kobo,
        "available_amount_kobo": execution.available_amount_kobo,
        "remaining_kobo": execution.remaining_kobo,
        "payment_count": 0
        if execution.salary_payment_id is None
        else session.scalar(
            select(func.count())
            .select_from(SplitExecutionPayment)
            .where(SplitExecutionPayment.execution_id == execution.id)
        )
        or 1,
        "salary_balance_kobo": max(
            0, ledger_service.get_account_balance(session, account.ledger_account_id)
        )
        if account
        else None,
        "execution": {"id": execution.id, "trigger": execution.trigger, "status": execution.status},
        "items": out,
    }


def list_executions(
    session: Session, *, owner_id: UUID, limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    """Return an owner's split history, newest first, without item detail."""
    total = session.scalar(
        select(func.count()).select_from(SplitExecution).where(SplitExecution.user_id == owner_id)
    )
    rows = list(
        session.scalars(
            select(SplitExecution)
            .where(SplitExecution.user_id == owner_id)
            .order_by(SplitExecution.created_at.desc(), SplitExecution.id)
            .limit(limit)
            .offset(offset)
        )
    )
    totals = {
        (execution_id, destination_type, status): int(amount)
        for execution_id, destination_type, status, amount in session.execute(
            select(
                SplitExecutionItem.execution_id,
                SplitExecutionItem.destination_type,
                SplitExecutionItem.status,
                func.sum(SplitExecutionItem.allocated_kobo),
            )
            .where(SplitExecutionItem.execution_id.in_([e.id for e in rows]))
            .group_by(
                SplitExecutionItem.execution_id,
                SplitExecutionItem.destination_type,
                SplitExecutionItem.status,
            )
        )
    }
    return {
        "total": total or 0,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": e.id,
                "source": _source(e),
                "salary_payment_id": e.salary_payment_id,
                "trigger": e.trigger,
                "status": e.status,
                "currency": e.currency,
                "base_amount_kobo": e.base_amount_kobo,
                "available_amount_kobo": e.available_amount_kobo,
                "remaining_kobo": e.remaining_kobo,
                "wallet_allocated_kobo": totals.get((e.id, "wallet", "success"), 0),
                "beneficiary_paid_kobo": totals.get((e.id, "beneficiary", "success"), 0),
                "beneficiary_pending_kobo": totals.get((e.id, "beneficiary", "pending"), 0),
                "started_at": e.started_at,
                "completed_at": e.completed_at,
            }
            for e in rows
        ],
    }


def list_rule_executions(
    session: Session, *, owner_id: UUID, rule_id: UUID, limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    """Return what each run did for one of the owner's rules, newest first.

    A deleted rule keeps its history, and every row shows the rule and destination as they were
    when that run happened.
    """
    owned = select(SplitRule.id).where(SplitRule.id == rule_id, SplitRule.user_id == owner_id)
    if session.scalar(owned) is None:
        raise NotFoundError(code="SPLIT_RULE_NOT_FOUND", message="Split rule not found.")
    query = (
        select(SplitExecutionItem, SplitExecution)
        .join(SplitExecution, SplitExecution.id == SplitExecutionItem.execution_id)
        .where(SplitExecutionItem.rule_id == rule_id, SplitExecution.user_id == owner_id)
    )
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.execute(
        query.order_by(
            SplitExecution.created_at.desc(), SplitExecution.id, SplitExecutionItem.ordinal
        )
        .limit(limit)
        .offset(offset)
    ).all()
    latest = _latest_transfers(session, [item for item, _ in rows])
    return {
        "total": total or 0,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "execution_id": execution.id,
                "source": _source(execution),
                "salary_payment_id": execution.salary_payment_id,
                "trigger": execution.trigger,
                "execution_status": execution.status,
                "currency": execution.currency,
                "started_at": execution.started_at,
                "completed_at": execution.completed_at,
                "rule_name": item.rule_snapshot.get("name"),
                "method": item.rule_snapshot.get("method"),
                "rule_value": item.rule_snapshot.get("value"),
                "destination_type": item.destination_type,
                "destination_id": item.destination_id,
                "destination_name": item.destination_snapshot.get("name"),
                "requested_kobo": item.requested_kobo,
                "allocated_kobo": item.allocated_kobo,
                "status": item.status,
                "reason": item.reason,
                "transaction_id": _transaction_id(item, latest.get(item.id)),
                "receipt_available": item.status == "success",
            }
            for item, execution in rows
        ],
    }


def get_execution(
    session: Session,
    *,
    execution_id: UUID,
    owner_id: UUID | None,
    pii_encryption_key: str | None = None,
) -> dict[str, Any]:
    """Return one execution with items. owner_id=None is for admin callers only."""
    query = select(SplitExecution).where(SplitExecution.id == execution_id)
    if owner_id is not None:
        query = query.where(SplitExecution.user_id == owner_id)
    execution = session.scalar(query)
    if execution is None:
        raise NotFoundError(code="SPLIT_EXECUTION_NOT_FOUND", message="Split run not found.")
    result = execution_response(session, execution, pii_encryption_key=pii_encryption_key)
    result["execution"].update(
        id=execution.id,
        started_at=execution.started_at,
        completed_at=execution.completed_at,
        funding_provenance=execution.funding_provenance,
    )
    return result
