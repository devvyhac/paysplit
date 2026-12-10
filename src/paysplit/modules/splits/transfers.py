"""Beneficiary reservation and idempotent transfer outcome application."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paysplit.common.config import get_settings
from paysplit.common.errors import ConflictError
from paysplit.common.logging import get_logger
from paysplit.common.security import decrypt_pii, encrypt_pii
from paysplit.core.ledger_rules import (
    plan_transfer_reserve,
    plan_transfer_reversal,
    plan_transfer_settle,
)
from paysplit.core.money import Money
from paysplit.core.transfer_state import validate_transfer_transition
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger import service as ledger
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.notifications import money_events
from paysplit.modules.splits.models import (
    AWAITING_APPROVAL_REASON,
    BeneficiaryTransfer,
    SplitExecution,
    SplitExecutionItem,
    TransferAttempt,
)
from paysplit.worker import JOB_TYPE_DISPATCH_TRANSFER, JOB_TYPE_VERIFY_TRANSFER, enqueue_job

logger = get_logger(__name__)


def sent_account(
    transfer: BeneficiaryTransfer, encryption_key: str | None = None
) -> dict[str, str] | None:
    """The bank details this attempt was sent to, with only the account's last four digits.

    None when the stored snapshot cannot be read with this key, so history still loads.
    """
    try:
        routing = json.loads(
            decrypt_pii(
                transfer.routing_snapshot_encrypted,
                encryption_key or get_settings().PII_ENCRYPTION_KEY,
            )
        )
    except ValueError:
        logger.error("Cannot read the routing snapshot of transfer %s", transfer.id)
        return None
    return {key: routing[key] for key in ("bank_name", "account_name", "account_last4")}


def reserve_beneficiary(
    session: Session,
    *,
    execution: SplitExecution,
    item: SplitExecutionItem,
    beneficiary: Beneficiary,
    salary_account: CollectionAccount,
    encryption_key: str | None = None,
) -> BeneficiaryTransfer:
    """Create one transfer and move available salary into pending payout atomically.

    An item with a live or successful transfer is returned unchanged; one whose earlier
    attempts failed or were reversed gets a new attempt under a new provider reference.
    """
    live = session.scalar(
        select(BeneficiaryTransfer).where(
            BeneficiaryTransfer.execution_item_id == item.id,
            BeneficiaryTransfer.status.in_(("pending", "processing", "success")),
        )
    )
    if live is not None:
        return live
    earlier = session.scalar(
        select(func.count())
        .select_from(BeneficiaryTransfer)
        .where(BeneficiaryTransfer.execution_item_id == item.id)
    )
    pending = ledger.get_or_create_system_account(session, "pending_payout", execution.currency)
    reference = f"ps_{item.id.hex}_{earlier + 1}" if earlier else f"ps_{item.id.hex}"
    reserve = ledger.post_plan(
        session,
        plan_transfer_reserve(
            salary_account_id=salary_account.ledger_account_id,
            pending_payout_account_id=pending.id,
            amount=Money(item.allocated_kobo, execution.currency),
            transfer_reference=reference,
        ),
        metadata={
            "user_id": str(execution.user_id),
            "execution_id": str(execution.id),
            "execution_item_id": str(item.id),
            "funding_provenance": execution.funding_provenance,
        },
    )
    routing = json.dumps(
        {
            "bank_code": beneficiary.bank_code,
            "bank_name": beneficiary.bank_name,
            "account_name": beneficiary.account_name,
            "account_number_encrypted": beneficiary.account_number_encrypted,
            "account_last4": beneficiary.account_last4,
        },
        sort_keys=True,
    )
    transfer = BeneficiaryTransfer(
        execution_item_id=item.id,
        user_id=execution.user_id,
        reference=reference,
        provider="simulator" if execution.funding_provenance == "simulated" else "paystack",
        provider_environment=get_settings().APP_ENV,
        funding_provenance=execution.funding_provenance,
        routing_snapshot_encrypted=encrypt_pii(
            routing, encryption_key or get_settings().PII_ENCRYPTION_KEY
        ),
        amount_kobo=item.allocated_kobo,
        currency=execution.currency,
        reservation_transaction_id=reserve.id,
        status="pending",
    )
    session.add(transfer)
    session.flush()
    item.status = "pending"
    enqueue_job(
        session,
        job_type=JOB_TYPE_DISPATCH_TRANSFER,
        payload={"transfer_id": str(transfer.id)},
        idempotency_key=f"dispatch:{transfer.id}",
    )
    return transfer


def apply_outcome(
    session: Session,
    *,
    reference: str,
    outcome: str,
    provider_transfer_id: str | None = None,
    source_provider: str | None = None,
    source_environment: str | None = None,
    amount_kobo: int | None = None,
    currency: str | None = None,
    verified: bool = False,
    awaiting_approval: bool | None = None,
) -> BeneficiaryTransfer:
    """Apply the same locked transition path for verification and provider events.

    `awaiting_approval` says whether the provider is holding an unfinished transfer for
    approval; None means this call learned nothing about it.
    """
    identity = session.execute(
        select(BeneficiaryTransfer.user_id, BeneficiaryTransfer.execution_item_id).where(
            BeneficiaryTransfer.reference == reference
        )
    ).first()
    if identity is None:
        raise ValueError("unknown transfer reference")
    user = session.scalar(select(User).where(User.id == identity.user_id).with_for_update())
    execution_id = session.scalar(
        select(SplitExecutionItem.execution_id).where(
            SplitExecutionItem.id == identity.execution_item_id
        )
    )
    if execution_id is None:
        raise ValueError("transfer item is missing")
    execution = session.scalar(
        select(SplitExecution).where(SplitExecution.id == execution_id).with_for_update()
    )
    transfer = session.scalar(
        select(BeneficiaryTransfer)
        .where(BeneficiaryTransfer.reference == reference)
        .with_for_update()
    )
    if transfer is None:
        raise ValueError("unknown transfer reference")
    item = session.scalar(
        select(SplitExecutionItem)
        .where(SplitExecutionItem.id == transfer.execution_item_id)
        .with_for_update()
    )
    if item is None or execution is None:
        raise ValueError("transfer relationship is incomplete")
    if source_provider is not None and source_provider != transfer.provider:
        raise ValueError("transfer provider identity mismatch")
    if source_environment is not None and source_environment != transfer.provider_environment:
        raise ValueError("transfer provider environment mismatch")
    if source_provider != "simulator" and (
        amount_kobo != transfer.amount_kobo or currency != transfer.currency
    ):
        raise ValueError("transfer amount or currency mismatch")
    if provider_transfer_id and transfer.provider_transfer_id not in {None, provider_transfer_id}:
        raise ValueError("provider transfer identity mismatch")
    if outcome not in {"processing", "success", "failed", "reversed"}:
        raise ValueError("invalid transfer outcome")
    # A repeated final outcome must not touch the item: a retry may now own its status.
    if transfer.status == outcome and outcome != "processing":
        return transfer
    if transfer.status == "failed" and outcome == "success":
        _flag_late_success(session, transfer)
        return transfer
    if (transfer.status in {"failed", "reversed"} and outcome != transfer.status) or (
        transfer.status == "success" and outcome in {"processing", "failed"}
    ):
        return transfer
    try:
        validate_transfer_transition(transfer.status, outcome, verified=verified)
    except ValueError as exc:
        raise ConflictError(code="ILLEGAL_TRANSFER_TRANSITION", message=str(exc)) from exc
    if provider_transfer_id:
        transfer.provider_transfer_id = provider_transfer_id
    previous_status = transfer.status
    if outcome == "processing":
        transfer.status = "processing"
        verify_number = int(
            session.scalar(
                select(func.count())
                .select_from(TransferAttempt)
                .where(TransferAttempt.transfer_id == transfer.id)
            )
            or 0
        )
        enqueue_job(
            session,
            job_type=JOB_TYPE_VERIFY_TRANSFER,
            payload={"transfer_id": str(transfer.id)},
            idempotency_key=f"verify:{transfer.id}:{verify_number}",
            run_at=datetime.now(UTC) + timedelta(seconds=min(300, 2**verify_number)),
        )
        item.status = "pending"
        if awaiting_approval is not None:
            item.reason = AWAITING_APPROVAL_REASON if awaiting_approval else None
    elif outcome == "success" and transfer.status != "success":
        pending = ledger.get_or_create_system_account(session, "pending_payout", transfer.currency)
        external = ledger.get_or_create_system_account(session, "external", transfer.currency)
        posting = ledger.post_plan(
            session,
            plan_transfer_settle(
                pending_payout_account_id=pending.id,
                external_account_id=external.id,
                amount=Money(transfer.amount_kobo, transfer.currency),
                transfer_reference=reference,
            ),
            metadata={"user_id": str(transfer.user_id), "transfer_id": str(transfer.id)},
        )
        transfer.settlement_transaction_id = posting.id
        transfer.succeeded_at = datetime.now(UTC)
        transfer.status = "success"
        item.status = "success"
        item.reason = None
        money_events.payout_succeeded(session, transfer=transfer, item=item)
    elif outcome in {"failed", "reversed"}:
        if transfer.status == "success" or transfer.reversal_transaction_id is not None:
            if not verified or outcome != "reversed":
                return transfer
            pending = ledger.get_or_create_system_account(session, "external", transfer.currency)
            salary = session.scalar(
                select(LedgerAccount)
                .join(CollectionAccount, CollectionAccount.ledger_account_id == LedgerAccount.id)
                .where(CollectionAccount.user_id == transfer.user_id)
            )
            posting = ledger.post_plan(
                session,
                plan_transfer_reversal(
                    pending_payout_account_id=pending.id,
                    salary_account_id=salary.id,
                    amount=Money(transfer.amount_kobo, transfer.currency),
                    transfer_reference=f"{reference}:post-success",
                ),
                metadata={
                    "user_id": str(transfer.user_id),
                    "transfer_id": str(transfer.id),
                    "verified_reversal": True,
                },
            )
            transfer.reversal_transaction_id = posting.id
        else:
            pending = ledger.get_or_create_system_account(
                session, "pending_payout", transfer.currency
            )
            salary = session.scalar(
                select(LedgerAccount)
                .join(CollectionAccount, CollectionAccount.ledger_account_id == LedgerAccount.id)
                .where(CollectionAccount.user_id == transfer.user_id)
            )
            posting = ledger.post_plan(
                session,
                plan_transfer_reversal(
                    pending_payout_account_id=pending.id,
                    salary_account_id=salary.id,
                    amount=Money(transfer.amount_kobo, transfer.currency),
                    transfer_reference=reference,
                ),
                metadata={"user_id": str(transfer.user_id), "transfer_id": str(transfer.id)},
            )
            transfer.release_transaction_id = posting.id
        transfer.status = outcome
        item.status = "reversed" if outcome == "reversed" else "failed"
        item.reason = None
        money_events.payout_failed(session, transfer=transfer, item=item)
    if transfer.status != previous_status and transfer.status in {"success", "failed", "reversed"}:
        _audit_outcome(session, transfer, previous_status)
    session.flush()  # sessions run with autoflush=False; persist item status before re-reading
    statuses = list(
        session.scalars(
            select(SplitExecutionItem.status).where(SplitExecutionItem.execution_id == execution.id)
        )
    )
    if any(status == "pending" for status in statuses):
        execution.status = "pending"
        execution.completed_at = None
    elif any(status in {"failed", "reversed"} for status in statuses):
        execution.status = (
            "partially_completed" if any(status == "success" for status in statuses) else "failed"
        )
        execution.completed_at = datetime.now(UTC)
    else:
        execution.status = (
            "partially_completed"
            if any(status == "skipped" for status in statuses)
            else "successful"
        )
        execution.completed_at = datetime.now(UTC)
    if execution.completed_at is not None and user is not None:
        money_events.split_completed(session, user=user, execution=execution)
    return transfer


def _audit_outcome(session: Session, transfer: BeneficiaryTransfer, previous_status: str) -> None:
    audit_service.record(
        session,
        action=f"transfer.{transfer.status}",
        actor_role="system",
        target_type="beneficiary_transfer",
        target_id=str(transfer.id),
        metadata=_audit_details(transfer) | {"previous_status": previous_status},
    )


def _audit_details(transfer: BeneficiaryTransfer) -> dict[str, str | int]:
    return {
        "user_id": str(transfer.user_id),
        "execution_item_id": str(transfer.execution_item_id),
        "reference": transfer.reference,
        "amount_kobo": transfer.amount_kobo,
    }


def _flag_late_success(session: Session, transfer: BeneficiaryTransfer) -> None:
    """Report a payout the provider says was paid after its money was already released.

    Nothing is moved: someone has to check with the provider whether the beneficiary was paid,
    and whether a retry paid them again.
    """
    logger.error(
        "Provider reports success for failed transfer %s (reference %s, %s kobo): "
        "the amount was already returned to the salary account, check for a double payment",
        transfer.id,
        transfer.reference,
        transfer.amount_kobo,
    )
    audit_service.record(
        session,
        action="transfer.success_after_failure",
        actor_role="system",
        target_type="beneficiary_transfer",
        target_id=str(transfer.id),
        metadata=_audit_details(transfer),
    )
