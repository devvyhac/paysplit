"""Customer split preview and Run Now API."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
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
    salary_payment_id: UUID


class RunNowRequest(SplitRequest):
    confirm: bool = Field(strict=True)


class SplitItemResponse(BaseModel):
    ordinal: int
    rule_id: UUID
    destination_type: str
    destination_id: UUID
    requested_kobo: int
    available_before_kobo: int
    allocated_kobo: int
    status: str
    reason: str | None


class SplitResponse(BaseModel):
    salary_payment_id: UUID
    currency: str
    base_amount_kobo: int
    available_amount_kobo: int
    remaining_kobo: int
    items: list[SplitItemResponse]
    blockers: list[str] | None = None
    execution: dict | None = None


@router.post("/preview", response_model=SplitResponse)
def preview(body: SplitRequest, user: VerifiedUser, session: Database) -> dict:
    """Return an advisory plan without creating financial or audit records."""
    return service.preview_split(session, payment_id=body.salary_payment_id, owner_id=user.id)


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
