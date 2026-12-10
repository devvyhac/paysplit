"""Admin-only inspection endpoints. Each successful read is written to `audit_logs`."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.errors import BadRequestError
from paysplit.core.kyc_types import KycStatus
from paysplit.modules.admin import service
from paysplit.modules.admin.audit import record_read
from paysplit.modules.auth.dependencies import require_admin
from paysplit.modules.auth.models import User
from paysplit.modules.reconciliation import provider_report

Admin = Annotated[User, Depends(require_admin)]
Database = Annotated[Session, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=100)]
# UTC days, both included. Same parameter names as the transaction history.
DateFrom = Annotated[date | None, Query(alias="from")]
DateTo = Annotated[date | None, Query(alias="to")]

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
    pay_in_eligible: bool
    pay_in_ineligible_reason: str | None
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


class AdminSalaryAccount(SalaryAccountSummary):
    provider: str
    account_name_masked: str | None
    balance_kobo: int


class AdminWallet(BaseModel):
    id: UUID
    name: str
    category: str
    currency: str
    balance_kobo: int
    archived_at: datetime | None
    created_at: datetime


class AdminBeneficiary(BaseModel):
    id: UUID
    name_masked: str
    category: str
    bank_name: str
    account_name_masked: str
    account_number_masked: str
    removed_at: datetime | None
    created_at: datetime


class AdminRule(BaseModel):
    id: UUID
    name: str
    destination_type: str
    destination_id: UUID
    destination_name: str | None
    method: str
    value: str
    priority: int
    status: str
    created_at: datetime


class AdminRunItem(BaseModel):
    rule_id: UUID
    rule_name: str | None
    method: str | None
    rule_value: int | None
    destination_type: str
    destination_id: UUID
    destination_name: str | None
    destination_detail: str | None
    requested_kobo: int
    allocated_kobo: int
    status: str
    reason: str | None


class AdminRun(BaseModel):
    id: UUID
    source: str
    salary_payment_id: UUID | None
    trigger: str
    status: str
    funding_provenance: str
    currency: str
    base_amount_kobo: int
    available_amount_kobo: int
    remaining_kobo: int
    started_at: datetime
    completed_at: datetime | None
    items: list[AdminRunItem]


class AdminPaymentHistory(BaseModel):
    total: int
    items: list[AdminSalaryPayment]


class AdminRunHistory(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[AdminRun]


class AdminUserDetail(AdminUser):
    salary_account: AdminSalaryAccount | None
    expected_salary_day: int | None
    wallets: list[AdminWallet]
    beneficiaries: list[AdminBeneficiary]
    rules: list[AdminRule]
    # The newest 20; page the rest with GET /admin/salary-payments?user_id=
    salary_payments: AdminPaymentHistory
    split_executions: AdminRunHistory


class LedgerMismatch(BaseModel):
    account_id: UUID
    account_type: str
    cached_balance_kobo: int
    computed_balance_kobo: int


class ReconciliationIssue(BaseModel):
    kind: Literal[
        "missing_locally",
        "missing_at_provider",
        "amount_mismatch",
        "status_mismatch",
        "no_salary_account",
    ]
    reference: str
    # The salary payment or transfer; null when only the provider has the record.
    record_id: UUID | None
    user_id: UUID | None
    local_amount_kobo: int | None
    provider_amount_kobo: int | None
    local_status: str | None
    provider_status: str | None
    account_number_masked: str | None
    occurred_at: datetime | None


class ProviderCheck(BaseModel):
    status: Literal["checked", "failed", "not_applicable"]
    error_code: str | None


class ReconciliationExclusions(BaseModel):
    """Records that moved no money at the provider, so are not expected to be there."""

    test_pay_ins: int
    simulator_records: int
    mock_transfers: int
    other_environment_transfers: int
    # Provider transfers without a PaySplit reference, e.g. another project on the account.
    foreign_provider_transfers: int


class ReconciliationResponse(BaseModel):
    date_from: date
    date_to: date
    generated_at: datetime
    provider: str
    pay_in_check: ProviderCheck
    transfer_check: ProviderCheck
    ledger_mismatches: list[LedgerMismatch]
    pay_in_issues: list[ReconciliationIssue]
    transfer_issues: list[ReconciliationIssue]
    excluded: ReconciliationExclusions
    issue_count: int


_DEFAULT_PERIOD = timedelta(days=30)
_MAX_PERIOD = timedelta(days=92)


@router.get("/reconciliation", response_model=ReconciliationResponse)
def get_reconciliation(
    request: Request,
    admin: Admin,
    session: Database,
    date_from: DateFrom = None,
    date_to: DateTo = None,
) -> dict[str, Any]:
    """Compare our records with the payment provider's and check ledger balances.

    Read from the provider on each call; nothing is corrected. `from` and `to` bound pay-ins by
    payment date and transfers by creation date (default: the last 30 days, at most 92).
    Ledger balances are always checked in full.
    """
    today = datetime.now(UTC).date()
    date_to = date_to or today
    date_from = date_from or date_to - _DEFAULT_PERIOD
    if not date(2000, 1, 1) <= date_from <= date_to <= today + timedelta(days=1):
        raise BadRequestError(
            code="INVALID_PERIOD", message="`from` must not be after `to`, or `to` in the future."
        )
    if date_to - date_from > _MAX_PERIOD:
        raise BadRequestError(code="PERIOD_TOO_LONG", message="Choose at most 92 days.")
    # No database transaction stays open while the provider is called.
    session.commit()
    result = provider_report.build(
        session,
        request.app.state.payment_provider,
        date_from=date_from,
        date_to=date_to,
        app_env=request.app.state.settings.APP_ENV,
    )
    issues = result["pay_in_issues"] + result["transfer_issues"]
    record_read(
        session,
        request,
        admin,
        "admin.reconciliation_viewed",
        metadata={
            "from": date_from.isoformat(),
            "to": date_to.isoformat(),
            "issue_count": result["issue_count"],
            "user_ids": sorted({str(i["user_id"]) for i in issues if i["user_id"]}),
        },
    )
    return result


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
    q: Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")] = None,
    kyc_status: KycStatus | None = None,
    status: Literal["active", "suspended", "disabled"] | None = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    limit: Limit = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Users with KYC state and salary account, newest first.

    `q` matches part of a name or email; `from` and `to` filter on the registration date.
    """
    result = service.list_users(
        session,
        search=q,
        kyc_status=kyc_status.value if kyc_status else None,
        status=status,
        date_from=date_from,
        date_to=date_to,
        pay_in_provider=request.app.state.settings.test_pay_in_provider,
        limit=limit,
        cursor=cursor,
    )
    record_read(
        session,
        request,
        admin,
        "admin.users_listed",
        target_type="user",
        metadata={
            "user_ids": [str(item["id"]) for item in result["items"]],
            # Not the term itself, which is usually a name or an email address.
            "searched": bool(q),
        },
    )
    return result


@router.get("/users/{user_id}", response_model=AdminUserDetail)
def get_user(
    user_id: UUID,
    request: Request,
    admin: Admin,
    session: Database,
    runs_limit: Limit = 20,
    runs_offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, Any]:
    """One user's accounts, destinations, rules, salary payments and split runs."""
    settings = request.app.state.settings
    result = service.user_detail(
        session,
        user_id,
        pay_in_provider=settings.test_pay_in_provider,
        pii_encryption_key=settings.PII_ENCRYPTION_KEY,
        runs_limit=runs_limit,
        runs_offset=runs_offset,
    )
    record_read(
        session, request, admin, "admin.user_viewed", target_type="user", target_id=str(user_id)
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
    date_from: DateFrom = None,
    date_to: DateTo = None,
    limit: Limit = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Salary pay-ins across all users, newest first. `from` and `to` filter on payment date."""
    result = service.list_salary_payments(
        session,
        user_id=user_id,
        status=status,
        funding_provenance=funding_provenance,
        date_from=date_from,
        date_to=date_to,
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
    date_from: DateFrom = None,
    date_to: DateTo = None,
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
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        cursor=cursor,
    )
    record_read(session, request, admin, "admin.audit_logs_listed", target_type="audit_log")
    return result
