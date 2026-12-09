"""Customer split preview and Run Now API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.schemas import BaseRequest
from paysplit.modules.auth.dependencies import require_verified_split_email
from paysplit.modules.auth.models import User
from paysplit.modules.splits import service

router = APIRouter(prefix="/splits", tags=["Split Execution"])
Database = Annotated[Session, Depends(get_db)]
VerifiedUser = Annotated[User, Depends(require_verified_split_email)]


class SplitRequest(BaseRequest):
    # Optional: a split always covers all unsplit salary; omit to let the server pick the anchor.
    salary_payment_id: UUID | None = None


class RunSplitRequest(BaseRequest):
    salary_payment_id: UUID


class RunNowRequest(RunSplitRequest):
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
    destination_name: str | None = None
    destination_detail: str | None = None
    destination_balance_kobo: int | None = None
    destination_balance_after_kobo: int | None = None


class SplitResponse(BaseModel):
    salary_payment_id: UUID
    currency: str
    payment_count: int | None = None
    base_amount_kobo: int
    available_amount_kobo: int
    remaining_kobo: int
    salary_balance_kobo: int | None = None
    items: list[SplitItemResponse]
    blockers: list[str] | None = None
    execution: dict | None = None


class ExecutionSummary(BaseModel):
    id: UUID
    salary_payment_id: UUID
    trigger: str
    status: str
    currency: str
    base_amount_kobo: int
    available_amount_kobo: int
    remaining_kobo: int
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
def get_history_item(execution_id: UUID, user: VerifiedUser, session: Database) -> dict[str, Any]:
    """Return one of the caller's split runs with per-rule outcomes."""
    return service.get_execution(session, execution_id=execution_id, owner_id=user.id)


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
    result = service.execution_response(session, execution)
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
    """Commit a confirmed salary split once using the supplied idempotency key."""
    if body.confirm is not True:
        from paysplit.common.errors import ConflictError

        raise ConflictError(
            code="CONFIRMATION_REQUIRED", message="Set confirm to true to run this split."
        )
    execution = service.execute_split(
        session,
        payment_id=body.salary_payment_id,
        owner_id=user.id,
        trigger="manual",
        idempotency_key=idempotency_key,
        pii_encryption_key=request.app.state.settings.PII_ENCRYPTION_KEY,
    )
    assert execution is not None
    result = service.execution_response(session, execution)
    session.commit()
    return result
