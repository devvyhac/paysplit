"""Read-only split previews and idempotent wallet-only execution."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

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
from paysplit.modules.splits.models import SplitExecution, SplitExecutionItem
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
    session: Session, payment: SalaryPayment, *, lock: bool = False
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
    return inputs, records, min(payment.amount_kobo, max(0, balance)), account_blockers


def _usage(session: Session, user_id: UUID, now: datetime) -> tuple[int, int]:
    local_now = now.astimezone(ZoneInfo("Africa/Lagos"))
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(
        UTC
    )
    rows = session.execute(
        select(LedgerTransaction.created_at, LedgerEntry.signed_amount)
        .join(LedgerEntry, LedgerEntry.transaction_id == LedgerTransaction.id)
        .where(
            LedgerTransaction.event_type == "wallet_allocation",
            LedgerTransaction.metadata_json["user_id"].as_string() == str(user_id),
        )
    ).all()
    daily = sum(-amount for at, amount in rows if at >= day_start and amount < 0)
    monthly = sum(-amount for at, amount in rows if at >= month_start and amount < 0)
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
                RestrictedActionKind.SPLIT_EXECUTION,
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
        kyc_service.assert_kyc_approved(session, user, action="split_execution")
    except ForbiddenError as exc:
        if exc.code not in blockers:
            blockers.append(exc.code)
    return blockers


def _serialize(plan: Any) -> list[dict[str, Any]]:
    return [
        {
            "ordinal": i,
            "rule_id": d.rule.id,
            "destination_type": d.rule.destination_type,
            "destination_id": d.rule.destination_id,
            "requested_kobo": d.requested_kobo,
            "available_before_kobo": d.available_before_kobo,
            "allocated_kobo": d.allocated_kobo,
            "status": d.status,
            "reason": d.reason,
        }
        for i, d in enumerate(plan.items, 1)
    ]


def preview_split(session: Session, *, payment_id: UUID, owner_id: UUID) -> dict[str, Any]:
    payment = _payment(session, payment_id, owner_id=owner_id, lock=False)
    if payment.status != "credited" or payment.ledger_transaction_id is None:
        raise ConflictError(
            code="UNCONFIRMED_PAYMENT", message="Only confirmed salary payments can be split."
        )
    _verify_salary_credit(session, payment)
    if session.scalar(
        select(SplitExecution.id).where(SplitExecution.salary_payment_id == payment.id)
    ):
        raise ConflictError(
            code="ALREADY_EXECUTED", message="This payment already has a split execution."
        )
    user = session.get(User, owner_id)
    if user is None:
        raise NotFoundError(code="USER_NOT_FOUND", message="User not found.")
    rules, _records, available, blockers = _inputs(session, payment)
    blockers.extend(_gate_blockers(session, user, available))
    plan = plan_split(payment.amount_kobo, available, rules)
    if not any(decision.allocated_kobo > 0 for decision in plan.items):
        blockers.append("NO_ALLOCATIONS")
    if not {"ACCOUNT_INACTIVE", "KYC_REQUIRED"}.intersection(blockers) and _tier_blocked(
        session, user, plan, datetime.now(UTC)
    ):
        blockers.append("TIER_LIMIT_EXCEEDED")
    if any(d.rule.destination_type == "beneficiary" and d.allocated_kobo > 0 for d in plan.items):
        blockers.append("BENEFICIARY_RESERVATION_UNAVAILABLE")
    return {
        "salary_payment_id": payment.id,
        "currency": payment.currency,
        "base_amount_kobo": payment.amount_kobo,
        "available_amount_kobo": available,
        "remaining_kobo": plan.remaining_kobo,
        "items": _serialize(plan),
        "blockers": sorted(set(blockers)),
    }


def execute_split(
    session: Session,
    *,
    payment_id: UUID,
    trigger: Literal["automatic", "manual"],
    owner_id: UUID | None = None,
    idempotency_key: str | None = None,
) -> SplitExecution | None:
    """Commit a wallet-only execution, or return None when automatic work is deferred."""
    payment = _payment(session, payment_id, owner_id=owner_id, lock=True)
    existing = session.scalar(
        select(SplitExecution).where(SplitExecution.salary_payment_id == payment.id)
    )
    if existing is not None:
        if trigger == "automatic":
            return existing
        if existing.user_id == owner_id and existing.idempotency_key == idempotency_key:
            return existing
        raise ConflictError(
            code="ALREADY_EXECUTED", message="This payment already has an execution."
        )
    if trigger == "manual" and idempotency_key:
        key_owner = session.scalar(
            select(SplitExecution).where(
                SplitExecution.user_id == owner_id,
                SplitExecution.idempotency_key == idempotency_key,
            )
        )
        if key_owner is not None:
            if key_owner.salary_payment_id == payment.id:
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
    _verify_salary_credit(session, payment)
    user = session.scalar(select(User).where(User.id == payment.user_id).with_for_update())
    if user is None:
        raise NotFoundError(code="USER_NOT_FOUND", message="User not found.")
    rules, records, available, readiness = _inputs(session, payment, lock=True)
    if readiness:
        if trigger == "automatic":
            return None
        raise ForbiddenError(code=readiness[0], message="The salary account is not active.")
    try:
        kyc_service.assert_kyc_approved(session, user, action="split_execution")
    except ForbiddenError:
        if trigger == "automatic":
            return None
        raise
    if payment.funding_provenance not in {"simulated", "provider_verified"}:
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="FUNDING_MODE_MISMATCH", message="Payment funding provenance is not executable."
        )
    if not rules:
        if trigger == "automatic":
            return None
        raise ConflictError(code="NO_ALLOCATIONS", message="No active split rules are available.")
    plan = plan_split(payment.amount_kobo, available, rules)
    if not any(d.allocated_kobo > 0 for d in plan.items):
        if trigger == "automatic":
            return None
        raise ConflictError(code="NO_ALLOCATIONS", message="No split rules can allocate funds.")
    if any(d.rule.destination_type == "beneficiary" and d.allocated_kobo > 0 for d in plan.items):
        if trigger == "automatic":
            return None
        raise ConflictError(
            code="BENEFICIARY_RESERVATION_UNAVAILABLE",
            message="Beneficiary reservations are not available yet.",
        )

    # Tier limits share a single user-level serialization lock. Count wallet postings
    # in Lagos calendar windows; beneficiary reserves are added by story 4.2.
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
                    RestrictedActionKind.SPLIT_EXECUTION,
                    daily_spent_kobo=projected_daily,
                    monthly_spent_kobo=projected_monthly,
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
        salary_payment_id=payment.id,
        trigger=trigger,
        status=("partially_completed" if successful_count and skipped_count else "successful"),
        currency=payment.currency,
        funding_provenance=payment.funding_provenance,
        base_amount_kobo=payment.amount_kobo,
        available_amount_kobo=available,
        remaining_kobo=plan.remaining_kobo,
        idempotency_key=idempotency_key if trigger == "manual" else None,
    )
    session.add(execution)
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
            status="success" if decision.allocated_kobo else "skipped",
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
            assert isinstance(destination, Wallet)
            account = session.get(CollectionAccount, payment.collection_account_id)
            assert account is not None
            posting = ledger_service.post_plan(
                session,
                plan_wallet_allocation(
                    salary_account_id=account.ledger_account_id,
                    wallet_account_id=destination.ledger_account_id,
                    amount=Money(decision.allocated_kobo, payment.currency),
                    execution_item_id=item.id,
                ),
                metadata={
                    "user_id": str(user.id),
                    "salary_payment_id": str(payment.id),
                    "execution_id": str(execution.id),
                    "funding_provenance": payment.funding_provenance,
                },
            )
            item.wallet_ledger_transaction_id = posting.id
    audit_service.record(
        session,
        action="split.execution_created",
        actor_user_id=user.id,
        actor_role="system" if trigger == "automatic" else "user",
        target_type="split_execution",
        target_id=str(execution.id),
        metadata={
            "salary_payment_id": str(payment.id),
            "trigger": trigger,
            "funding_provenance": payment.funding_provenance,
        },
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
    return {
        "salary_payment_id": execution.salary_payment_id,
        "currency": execution.currency,
        "base_amount_kobo": execution.base_amount_kobo,
        "available_amount_kobo": execution.available_amount_kobo,
        "remaining_kobo": execution.remaining_kobo,
        "execution": {"id": execution.id, "trigger": execution.trigger, "status": execution.status},
        "items": [
            {
                "ordinal": i.ordinal,
                "rule_id": i.rule_id,
                "destination_type": i.destination_type,
                "destination_id": i.destination_id,
                "requested_kobo": i.requested_kobo,
                "available_before_kobo": i.available_before_kobo,
                "allocated_kobo": i.allocated_kobo,
                "status": i.status,
                "reason": i.reason,
            }
            for i in items
        ],
    }
