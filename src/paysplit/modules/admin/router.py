"""Admin-only inspection endpoints. Each successful read is written to `audit_logs`."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.core.kyc_types import KycStatus
from paysplit.modules.admin import service
from paysplit.modules.admin.audit import record_read
from paysplit.modules.auth.dependencies import require_admin
from paysplit.modules.auth.models import User

Admin = Annotated[User, Depends(require_admin)]
Database = Annotated[Session, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=100)]

router = APIRouter(prefix="/admin", tags=["Admin inspection"])


class SalaryTotals(BaseModel):
    funding_provenance: str
    status: str
    count: int
    amount_kobo: int


class OverviewResponse(BaseModel):
    customers: int
    customers_by_kyc_status: dict[str, int]
    salary_payments: list[SalaryTotals]
    split_executions_by_status: dict[str, int]
    transfers_by_status: dict[str, int]


class SalaryAccountSummary(BaseModel):
    status: str
    bank_name: str | None
    account_number_masked: str | None


class AdminUser(BaseModel):
    id: UUID
    email_masked: str
    first_name: str
    last_name: str
    role: str
    status: str
    email_verified: bool
    country: str | None
    phone_masked: str | None
    kyc_status: str
    kyc_tier: str
    id_type: str | None
    identifier_masked: str | None
    salary_account: SalaryAccountSummary | None
    created_at: datetime


class AdminUserList(BaseModel):
    items: list[AdminUser]
    next_cursor: str | None


class AdminSalaryPayment(BaseModel):
    id: UUID
    user_id: UUID | None
    email_masked: str | None
    amount_kobo: int
    currency: str
    status: str
    funding_provenance: str
    provider: str
    provider_reference: str
    account_number_masked: str
    split_execution_id: UUID | None
    split_status: str | None
    paid_at: datetime
    created_at: datetime


class AdminSalaryPaymentList(BaseModel):
    items: list[AdminSalaryPayment]
    next_cursor: str | None


class AuditEntry(BaseModel):
    id: UUID
    created_at: datetime
    actor_user_id: UUID | None
    actor_role: str | None
    action: str
    target_type: str | None
    target_id: str | None
    ip_address_masked: str | None
    request_id: str | None
    metadata: dict[str, Any]


class AuditEntryList(BaseModel):
    items: list[AuditEntry]
    next_cursor: str | None


@router.get("/overview", response_model=OverviewResponse)
def get_overview(request: Request, admin: Admin, session: Database) -> dict[str, Any]:
    """Platform totals. Counts and sums only."""
    result = service.overview(session)
    record_read(session, request, admin, "admin.overview_viewed")
    return result


@router.get("/users", response_model=AdminUserList)
def list_users(
    request: Request,
    admin: Admin,
    session: Database,
    kyc_status: KycStatus | None = None,
    status: Literal["active", "suspended", "disabled"] | None = None,
    limit: Limit = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Users with KYC state and salary account, newest first."""
    result = service.list_users(
        session,
        kyc_status=kyc_status.value if kyc_status else None,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    record_read(
        session,
        request,
        admin,
        "admin.users_listed",
        target_type="user",
        metadata={"user_ids": [str(item["id"]) for item in result["items"]]},
    )
    return result


@router.get("/salary-payments", response_model=AdminSalaryPaymentList)
def list_salary_payments(
    request: Request,
    admin: Admin,
    session: Database,
    user_id: UUID | None = None,
    status: Literal["credited", "unmatched"] | None = None,
    funding_provenance: Literal["simulated", "provider_verified", "unknown"] | None = None,
    limit: Limit = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Salary pay-ins across all users, newest first."""
    result = service.list_salary_payments(
        session,
        user_id=user_id,
        status=status,
        funding_provenance=funding_provenance,
        limit=limit,
        cursor=cursor,
    )
    user_ids = {str(item["user_id"]) for item in result["items"] if item["user_id"]}
    record_read(
        session,
        request,
        admin,
        "admin.salary_payments_listed",
        target_type="user" if user_id else "salary_payment",
        target_id=str(user_id) if user_id else None,
        metadata={"user_ids": sorted(user_ids)},
    )
    return result


@router.get("/audit-logs", response_model=AuditEntryList)
def list_audit_logs(
    request: Request,
    admin: Admin,
    session: Database,
    action: str | None = None,
    actor_user_id: UUID | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    limit: Limit = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """The audit log, newest first. This read is logged after the page is fetched."""
    result = service.list_audit_logs(
        session,
        action=action,
        actor_user_id=actor_user_id,
        target_type=target_type,
        target_id=target_id,
        limit=limit,
        cursor=cursor,
    )
    record_read(session, request, admin, "admin.audit_logs_listed", target_type="audit_log")
    return result
