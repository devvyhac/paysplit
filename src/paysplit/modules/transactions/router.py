"""Transaction history, detail, receipt and statement endpoints (FR-22, FR-23)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.modules.auth.dependencies import require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.transactions import service

router = APIRouter(prefix="/transactions", tags=["Transactions"])
Database = Annotated[Session, Depends(get_db)]
Verified = Annotated[User, Depends(require_verified_email)]

TransactionType = Literal[
    "salary_received", "wallet_allocation", "beneficiary_transfer", "wallet_to_salary"
]
TransactionStatus = Literal["pending", "processing", "retrying", "success", "failed", "reversed"]


class TransactionSummary(BaseModel):
    id: str
    type: str
    reference: str
    description: str
    source: str
    destination: str
    status: str
    amount_kobo: int
    currency: str
    occurred_at: datetime
    wallet_id: UUID | None
    beneficiary_id: UUID | None
    category: str | None
    receipt_available: bool


class TransactionList(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[TransactionSummary]


class TransactionDetail(TransactionSummary):
    provider_reference: str | None
    execution_id: UUID | None
    rule: dict[str, Any] | None
    fees_kobo: int
    failure_reason: str | None
    status_note: str | None
    destination_account: dict[str, Any] | None


@router.get("", response_model=TransactionList)
def list_transactions(
    user: Verified,
    session: Database,
    type: Annotated[list[TransactionType] | None, Query()] = None,
    status: Annotated[list[TransactionStatus] | None, Query()] = None,
    wallet_id: UUID | None = None,
    beneficiary_id: UUID | None = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List the caller's transactions, newest first, with filters and search."""
    return service.list_transactions(
        session,
        user_id=user.id,
        types=list(type) if type else None,
        statuses=list(status) if status else None,
        wallet_id=wallet_id,
        beneficiary_id=beneficiary_id,
        date_from=date_from,
        date_to=date_to,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/statement")
def statement(
    user: Verified,
    session: Database,
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    format: Literal["csv", "pdf"] = "csv",
) -> Response:
    """Download a CSV or PDF statement for a selected period."""
    build = service.statement_csv if format == "csv" else service.statement_pdf
    body, filename = build(session, user_id=user.id, date_from=date_from, date_to=date_to)
    media = "text/csv; charset=utf-8" if format == "csv" else "application/pdf"
    return Response(
        content=body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{transaction_id}", response_model=TransactionDetail)
def get_transaction(
    transaction_id: str, request: Request, user: Verified, session: Database
) -> dict[str, Any]:
    """Return one transaction's full detail."""
    return service.get_transaction(
        session,
        user_id=user.id,
        transaction_id=transaction_id,
        pii_encryption_key=request.app.state.settings.PII_ENCRYPTION_KEY,
    )


@router.get("/{transaction_id}/receipt")
def receipt(transaction_id: str, request: Request, user: Verified, session: Database) -> Response:
    """Download a PDF receipt for a successful transaction."""
    body, filename = service.receipt_pdf(
        session,
        user_id=user.id,
        transaction_id=transaction_id,
        pii_encryption_key=request.app.state.settings.PII_ENCRYPTION_KEY,
    )
    return Response(
        content=body,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
