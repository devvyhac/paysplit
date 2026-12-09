"""Read-only split previews and idempotent wallet-only execution."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paysplit.common.config import get_settings
from paysplit.common.errors import ConflictError, ForbiddenError, NotFoundError
from paysplit.core.kyc_types import RestrictedActionKind
from paysplit.core.ledger_rules import plan_wallet_allocation
from paysplit.core.money import Money
from paysplit.core.split_engine import SplitRuleInput, plan_split
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc import service as kyc_service
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.ledger.models import LedgerEntry, LedgerTransaction
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import (
    BeneficiaryTransfer,
    FundingMode,
    SplitExecution,
    SplitExecutionItem,
    SplitExecutionPayment,
)
from paysplit.modules.splits.transfers import reserve_beneficiary
from paysplit.modules.wallets.models import Wallet


def _payment(
    session: Session, payment_id: UUID, *, owner_id: UUID | None, lock: bool
) -> SalaryPayment:
    stmt = select(SalaryPayment).where(SalaryPayment.id == payment_id)
    if owner_id is not None:
        stmt = stmt.where(SalaryPayment.user_id == owner_id)
    if lock:
        stmt = stmt.with_for_update()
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
    account = session.scalar(
        select(CollectionAccount).where(CollectionAccount.id == payment.collection_account_id)
    )
    if account is None or account.user_id != payment.user_id:
        return [], {}, 0, ["ACCOUNT_INACTIVE"]
    balance = ledger_service.get_account_balance(session, account.ledger_account_id)
    account_blockers = [] if account.status == "active" else ["ACCOUNT_INACTIVE"]
    rules_stmt = (
        select(SplitRule)
        .where(SplitRule.user_id == payment.user_id, SplitRule.status == "active")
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
        available = bool(destination and destination.user_id == payment.user_id)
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


def _unsplit_payments(
    session: Session, user_id: UUID, *, provenance: str | None, lock: bool
) -> list[SalaryPayment]:
    """Credited, posted salary payments no run has consumed yet, oldest first."""
    stmt = (
        select(SalaryPayment)
        .where(
            SalaryPayment.user_id == user_id,
            SalaryPayment.status == "credited",
            SalaryPayment.ledger_transaction_id.is_not(None),
            SalaryPayment.id.not_in(select(SplitExecutionPayment.salary_payment_id)),
            SalaryPayment.id.not_in(select(SplitExecution.salary_payment_id)),
        )
        .order_by(SalaryPayment.paid_at, SalaryPayment.id)
    )
    if provenance is not None:
        stmt = stmt.where(SalaryPayment.funding_provenance == provenance)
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


def _tier_blocked(session: Session, user: User, plan: Any, now: datetime) -> bool:
    daily, monthly = _usage(session, user.id, now)
    for decision in plan.items:
        if not decision.allocated_kobo:
            continue
        try:
            kyc_service.assert_can_disburse(
                session,
                user,
                decision.allocated_kobo,
                RestrictedActionKind.BENEFICIARY_PAYOUT
                if decision.rule.destination_type == "beneficiary"
                else RestrictedActionKind.SPLIT_EXECUTION,
                daily_spent_kobo=daily,
                monthly_spent_kobo=monthly,
            )
        except ForbiddenError as exc:
            if exc.code == "TIER_LIMIT_EXCEEDED":
                return True
            raise
        daily += decision.allocated_kobo
        monthly += decision.allocated_kobo
    return False


def _gate_blockers(session: Session, user: User, amount: int) -> list[str]:
    blockers: list[str] = []
    if user.status != "active":
        blockers.append("ACCOUNT_INACTIVE")
    try:
        kyc_service.assert_kyc_approved(session, user, action="split_execution", for_update=True)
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
        "destination_detail": f"{destination.bank_name} ••••{destination.account_last4}",
        "destination_balance_kobo": None,
    }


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


def preview_split(
    session: Session, *, owner_id: UUID, payment_id: UUID | None = None
) -> dict[str, Any]:
    """Advisory plan over ALL of the owner's unsplit salary, as one run would see it."""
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
    expected_provenance = (
        "simulated" if _database_funding_mode(session) == "simulator" else "provider_verified"
    )
    candidates = _unsplit_payments(session, owner_id, provenance=None, lock=False)
    if payment_id is not None and payment_id not in {p.id for p in candidates}:
        raise ConflictError(
            code="UNCONFIRMED_PAYMENT", message="Only confirmed salary payments can be split."
        )
    if not candidates:
        raise ConflictError(
            code="NO_UNSPLIT_PAYMENT",
            message="No unsplit salary found. Receive salary into your account first.",
        )
    blockers: list[str] = []
    payments = [p for p in candidates if p.funding_provenance == expected_provenance]
    if not payments:
        blockers.append("FUNDING_MODE_MISMATCH")
        payments = candidates
    for p in payments:
        _verify_salary_credit(session, p)
    anchor = payments[-1]
    base = sum(p.amount_kobo for p in payments)
    rules, records, available, account_blockers = _inputs(session, anchor, total_kobo=base)
    blockers.extend(account_blockers)
    blockers.extend(_gate_blockers(session, user, available))
    plan = plan_split(base, available, rules)
    if not any(decision.allocated_kobo > 0 for decision in plan.items):
        blockers.append("NO_ALLOCATIONS")
    if not {"ACCOUNT_INACTIVE", "KYC_REQUIRED"}.intersection(blockers) and _tier_blocked(
        session, user, plan, datetime.now(UTC)
    ):
        blockers.append("TIER_LIMIT_EXCEEDED")
    if (
        expected_provenance == "provider_verified"
        and not _paystack_payouts_configured()
        and any(
            d.rule.destination_type == "beneficiary" and d.allocated_kobo > 0 for d in plan.items
        )
    ):
        blockers.append("PAYOUT_PROVIDER_UNAVAILABLE")
    return {
        "salary_payment_id": anchor.id,
        "currency": anchor.currency,
        "payment_count": len(payments),
        "base_amount_kobo": base,
        "available_amount_kobo": available,
        "remaining_kobo": plan.remaining_kobo,
        "salary_balance_kobo": _salary_balance(session, anchor),
        "items": _serialize(session, plan, records),
        "blockers": sorted(set(blockers)),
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
    """Commit one run over every unsplit salary payment, or return None when automatic work
    is deferred. The triggering payment must be among them."""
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
    user = session.scalar(select(User).where(User.id == payment.user_id).with_for_update())
    if user is None:
        raise NotFoundError(code="USER_NOT_FOUND", message="User not found.")
    # Another run may have consumed this payment while we waited for the user lock.
    if (existing := _already_run()) is not None:
        return existing
    expected_provenance = (
        "simulated" if _database_funding_mode(session) == "simulator" else "provider_verified"
    )
    if payment.funding_provenance != expected_provenance:
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="FUNDING_MODE_MISMATCH", message="Payment funding provenance is not executable."
        )
    payments = _unsplit_payments(session, user.id, provenance=expected_provenance, lock=True)
    if payment.id not in {p.id for p in payments}:
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="UNCONFIRMED_PAYMENT", message="Only confirmed salary payments can be split."
        )
    for p in payments:
        _verify_salary_credit(session, p)
    anchor = payments[-1]
    base = sum(p.amount_kobo for p in payments)
    rules, records, available, readiness = _inputs(session, anchor, total_kobo=base, lock=True)
    if readiness:
        if trigger == "automatic":
            return None
        raise ForbiddenError(code=readiness[0], message="The salary account is not active.")
    try:
        kyc_service.assert_kyc_approved(session, user, action="split_execution", for_update=True)
    except ForbiddenError:
        if trigger == "automatic":
            return None
        raise
    if not rules:
        if trigger == "automatic":
            return None
        raise ConflictError(code="NO_ALLOCATIONS", message="No active split rules are available.")
    plan = plan_split(base, available, rules)
    if not any(d.allocated_kobo > 0 for d in plan.items):
        if trigger == "automatic":
            return None
        raise ConflictError(code="NO_ALLOCATIONS", message="No split rules can allocate funds.")
    if (
        expected_provenance == "provider_verified"
        and not _paystack_payouts_configured()
        and any(
            d.rule.destination_type == "beneficiary" and d.allocated_kobo > 0 for d in plan.items
        )
    ):
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="PAYOUT_PROVIDER_UNAVAILABLE",
            message="Paystack payouts are not configured for verified-funds mode.",
        )
    # Tier limits share a user-level serialization lock, including committed reserves.
    now = datetime.now(UTC)
    daily, monthly = _usage(session, user.id, now)
    projected_daily = daily
    projected_monthly = monthly
    for d in plan.items:
        if d.allocated_kobo:
            try:
                kyc_service.assert_can_disburse(
                    session,
                    user,
                    d.allocated_kobo,
                    RestrictedActionKind.BENEFICIARY_PAYOUT
                    if d.rule.destination_type == "beneficiary"
                    else RestrictedActionKind.SPLIT_EXECUTION,
                    daily_spent_kobo=projected_daily,
                    monthly_spent_kobo=projected_monthly,
                    for_update=True,
                )
            except ForbiddenError:
                if trigger == "automatic":
                    return None
                raise
            projected_daily += d.allocated_kobo
            projected_monthly += d.allocated_kobo

    successful_count = sum(1 for item in plan.items if item.allocated_kobo > 0)
    skipped_count = sum(1 for item in plan.items if item.allocated_kobo == 0)
    execution = SplitExecution(
        user_id=user.id,
        salary_payment_id=anchor.id,
        trigger=trigger,
        status=(
            "pending"
            if any(
                d.allocated_kobo and d.rule.destination_type == "beneficiary" for d in plan.items
            )
            else "partially_completed"
            if successful_count and skipped_count
            else "successful"
        ),
        completed_at=(
            None
            if any(
                d.allocated_kobo and d.rule.destination_type == "beneficiary" for d in plan.items
            )
            else now
        ),
        currency=anchor.currency,
        funding_provenance=expected_provenance,
        base_amount_kobo=base,
        available_amount_kobo=available,
        remaining_kobo=plan.remaining_kobo,
        idempotency_key=idempotency_key if trigger == "manual" else None,
    )
    session.add(execution)
    session.flush()
    for p in payments:
        session.add(
            SplitExecutionPayment(
                salary_payment_id=p.id, execution_id=execution.id, amount_kobo=p.amount_kobo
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
            destination_snapshot={
                "name": getattr(destination, "name", ""),
                "destination_type": rule.destination_type,
            },
        )
        session.add(item)
        session.flush()
        if decision.allocated_kobo:
            account = session.get(CollectionAccount, anchor.collection_account_id)
            assert account is not None
            if rule.destination_type == "wallet":
                assert isinstance(destination, Wallet)
                posting = ledger_service.post_plan(
                    session,
                    plan_wallet_allocation(
                        salary_account_id=account.ledger_account_id,
                        wallet_account_id=destination.ledger_account_id,
                        amount=Money(decision.allocated_kobo, anchor.currency),
                        execution_item_id=item.id,
                    ),
                    metadata={
                        "user_id": str(user.id),
                        "salary_payment_id": str(anchor.id),
                        "salary_payment_ids": [str(p.id) for p in payments],
                        "execution_id": str(execution.id),
                        "funding_provenance": expected_provenance,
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
            "salary_payment_id": str(anchor.id),
            "payment_count": len(payments),
            "trigger": trigger,
            "funding_provenance": expected_provenance,
        },
    )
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

    Wallet allocations and successful or in-flight payouts are never touched. The new
    attempt uses the beneficiary's current bank details.
    """
    # Same lock order as execution and transfer outcomes: user first, then the run.
    user = session.scalar(select(User).where(User.id == owner_id).with_for_update())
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
            .where(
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
            code="NOTHING_TO_RETRY", message="This split run has no failed payouts."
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
    payment = _payment(session, execution.salary_payment_id, owner_id=owner_id, lock=False)
    account = session.get(CollectionAccount, payment.collection_account_id)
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


def execution_response(session: Session, execution: SplitExecution) -> dict[str, Any]:
    items = list(
        session.scalars(
            select(SplitExecutionItem)
            .where(SplitExecutionItem.execution_id == execution.id)
            .order_by(SplitExecutionItem.ordinal)
        )
    )
    out: list[dict[str, Any]] = []
    for i in items:
        destination = session.get(
            Wallet if i.destination_type == "wallet" else Beneficiary, i.destination_id
        )
        info = _describe_destination(session, i.destination_type, destination)
        if info["destination_name"] is None:
            info["destination_name"] = (i.destination_snapshot or {}).get("name")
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
                **info,
                # Executed wallet allocations are already in the live balance.
                "destination_balance_after_kobo": info["destination_balance_kobo"],
            }
        )
    payment = session.get(SalaryPayment, execution.salary_payment_id)
    return {
        "salary_payment_id": execution.salary_payment_id,
        "currency": execution.currency,
        "base_amount_kobo": execution.base_amount_kobo,
        "available_amount_kobo": execution.available_amount_kobo,
        "remaining_kobo": execution.remaining_kobo,
        "payment_count": session.scalar(
            select(func.count())
            .select_from(SplitExecutionPayment)
            .where(SplitExecutionPayment.execution_id == execution.id)
        )
        or 1,
        "salary_balance_kobo": _salary_balance(session, payment) if payment else None,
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
    rows = session.scalars(
        select(SplitExecution)
        .where(SplitExecution.user_id == owner_id)
        .order_by(SplitExecution.created_at.desc(), SplitExecution.id)
        .limit(limit)
        .offset(offset)
    )
    return {
        "total": total or 0,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": e.id,
                "salary_payment_id": e.salary_payment_id,
                "trigger": e.trigger,
                "status": e.status,
                "currency": e.currency,
                "base_amount_kobo": e.base_amount_kobo,
                "available_amount_kobo": e.available_amount_kobo,
                "remaining_kobo": e.remaining_kobo,
                "started_at": e.started_at,
                "completed_at": e.completed_at,
            }
            for e in rows
        ],
    }


def get_execution(session: Session, *, execution_id: UUID, owner_id: UUID | None) -> dict[str, Any]:
    """Return one execution with items. owner_id=None is for admin callers only."""
    query = select(SplitExecution).where(SplitExecution.id == execution_id)
    if owner_id is not None:
        query = query.where(SplitExecution.user_id == owner_id)
    execution = session.scalar(query)
    if execution is None:
        raise NotFoundError(code="SPLIT_EXECUTION_NOT_FOUND", message="Split run not found.")
    result = execution_response(session, execution)
    result["execution"].update(
        id=execution.id,
        started_at=execution.started_at,
        completed_at=execution.completed_at,
        funding_provenance=execution.funding_provenance,
    )
    return result
