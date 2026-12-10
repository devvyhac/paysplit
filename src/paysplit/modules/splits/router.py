"""Customer split preview and Run Now API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.errors import BadRequestError, ConflictError
from paysplit.common.schemas import BaseRequest
from paysplit.modules.auth.dependencies import require_verified_split_email
from paysplit.modules.auth.models import User
from paysplit.modules.splits import service

router = APIRouter(prefix="/splits", tags=["Split Execution"])
Database = Annotated[Session, Depends(get_db)]
VerifiedUser = Annotated[User, Depends(require_verified_split_email)]


class SplitRequest(BaseRequest):
    # Optional: the oldest unsplit salary payment is split first; omit to let the server pick it.
    salary_payment_id: UUID | None = None


class RunNowRequest(BaseRequest):
    # Exactly one: the salary payment from the preview, or the plan_token of a balance preview.
    salary_payment_id: UUID | None = None
    plan_token: str | None = Field(default=None, min_length=64, max_length=64)
    confirm: bool = Field(strict=True)


class SplitItemResponse(BaseModel):
    ordinal: int
    rule_id: UUID
    rule_name: str | None = None
    method: str | None = None
    rule_value: int | None = None
    destination_type: str
    destination_id: UUID
    requested_kobo: int
    available_before_kobo: int
    allocated_kobo: int
    status: str
    reason: str | None
    # A failed payout that "retry failed" would send again.
    retryable: bool = False
    destination_name: str | None = None
    destination_detail: str | None = None
    destination_balance_kobo: int | None = None
    destination_balance_after_kobo: int | None = None
    # Executed runs only: the item's entry in /transactions; none for a skipped rule.
    transaction_id: str | None = None
    receipt_available: bool = False


class SplitResponse(BaseModel):
    # "balance": the leftover salary-account balance, with no salary payment behind it.
    source: str
    salary_payment_id: UUID | None
    plan_token: str | None = None
    currency: str
    payment_count: int | None = None
    # Salary previews only: when it was paid, and how many more wait after it.
    salary_paid_at: datetime | None = None
    waiting_payment_count: int | None = None
    base_amount_kobo: int
    available_amount_kobo: int
    remaining_kobo: int
    salary_balance_kobo: int | None = None
    items: list[SplitItemResponse]
    blockers: list[str] | None = None
    execution: dict | None = None


class ExecutionSummary(BaseModel):
    id: UUID
    source: str
    salary_payment_id: UUID | None
    trigger: str
    status: str
    currency: str
    base_amount_kobo: int
    available_amount_kobo: int
    remaining_kobo: int
    wallet_allocated_kobo: int
    # Confirmed payouts, and payouts still in flight; failed and reversed ones count in neither.
    beneficiary_paid_kobo: int
    beneficiary_pending_kobo: int
    started_at: datetime
    completed_at: datetime | None


class ExecutionListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[ExecutionSummary]


@router.get("", response_model=ExecutionListResponse)
def list_history(
    user: VerifiedUser,
    session: Database,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List the caller's split runs, newest first."""
    return service.list_executions(session, owner_id=user.id, limit=limit, offset=offset)


@router.get("/{execution_id}", response_model=SplitResponse)
def get_history_item(
    execution_id: UUID, request: Request, user: VerifiedUser, session: Database
) -> dict[str, Any]:
    """Return one of the caller's split runs with per-rule outcomes."""
    return service.get_execution(
        session,
        execution_id=execution_id,
        owner_id=user.id,
        pii_encryption_key=request.app.state.settings.PII_ENCRYPTION_KEY,
    )


@router.post("/{execution_id}/retry-failed", response_model=SplitResponse)
def retry_failed(
    execution_id: UUID, request: Request, user: VerifiedUser, session: Database
) -> dict:
    """Resend a run's failed beneficiary payouts."""
    execution = service.retry_failed_payouts(
        session,
        execution_id=execution_id,
        owner_id=user.id,
        pii_encryption_key=request.app.state.settings.PII_ENCRYPTION_KEY,
    )
    result = service.execution_response(
        session, execution, pii_encryption_key=request.app.state.settings.PII_ENCRYPTION_KEY
    )
    session.commit()
    return result


@router.post("/preview", response_model=SplitResponse)
def preview(body: SplitRequest, user: VerifiedUser, session: Database) -> dict:
    """Return an advisory plan without creating financial or audit records."""
    return service.preview_split(session, owner_id=user.id, payment_id=body.salary_payment_id)


@router.post("/run-now", response_model=SplitResponse)
def run_now(
    body: RunNowRequest,
    request: Request,
    response: Response,
    user: VerifiedUser,
    session: Database,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^\S+$")
    ],
) -> dict:
    """Commit a confirmed split once using the supplied idempotency key."""
    if body.confirm is not True:
        raise ConflictError(
            code="CONFIRMATION_REQUIRED", message="Set confirm to true to run this split."
        )
    pii_key = request.app.state.settings.PII_ENCRYPTION_KEY
    if body.salary_payment_id is not None and body.plan_token is None:
        execution = service.execute_split(
            session,
            payment_id=body.salary_payment_id,
            owner_id=user.id,
            trigger="manual",
            idempotency_key=idempotency_key,
            pii_encryption_key=pii_key,
        )
    elif body.salary_payment_id is None and body.plan_token is not None:
        execution = service.execute_balance_split(
            session,
            owner_id=user.id,
            plan_token=body.plan_token,
            idempotency_key=idempotency_key,
            pii_encryption_key=pii_key,
        )
    else:
        raise BadRequestError(
            code="INVALID_RUN_REQUEST",
            message="Send either salary_payment_id or the plan_token from a balance preview.",
        )
    assert execution is not None
    result = service.execution_response(session, execution, pii_encryption_key=pii_key)
    session.commit()
    return result
