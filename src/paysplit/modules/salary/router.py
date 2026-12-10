"""The owner's salary payments."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.errors import ErrorEnvelope
from paysplit.modules.auth.dependencies import require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.salary import service

router = APIRouter(prefix="/salary-payments", tags=["Salary Payments"])
Database = Annotated[Session, Depends(get_db)]
Verified = Annotated[User, Depends(require_verified_email)]


class SalaryPaymentResponse(BaseModel):
    id: UUID
    amount_kobo: int
    currency: str
    status: str
    funding_provenance: str = Field(description="simulated, provider_verified or unknown")
    provider_reference: str
    account_number_masked: str = Field(description="Salary account the money arrived in")
    split_execution_id: UUID | None = Field(description="null until a split has used the payment")
    split_status: str | None
    transaction_id: str = Field(description="The payment in GET /transactions")
    paid_at: datetime
    created_at: datetime


class SalaryPaymentList(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[SalaryPaymentResponse]


@router.get(
    "",
    response_model=SalaryPaymentList,
    responses={code: {"model": ErrorEnvelope} for code in (401, 403)},
)
def list_salary_payments(
    response: Response,
    user: Verified,
    session: Database,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List the caller's salary payments, most recently paid first."""
    response.headers["Cache-Control"] = "no-store"
    return service.list_owned_payments(session, owner_id=user.id, limit=limit, offset=offset)


@router.get(
    "/{payment_id}",
    response_model=SalaryPaymentResponse,
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 404)},
)
def get_salary_payment(
    payment_id: UUID, response: Response, user: Verified, session: Database
) -> dict[str, Any]:
    """Return one of the caller's salary payments."""
    response.headers["Cache-Control"] = "no-store"
    return service.get_owned_payment(session, owner_id=user.id, payment_id=payment_id)
