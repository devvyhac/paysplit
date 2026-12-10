"""Admin-only test salary pay-ins: the payment simulator, or Paystack with a test key."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import PaymentProvider
from paysplit.common.db import get_db
from paysplit.common.errors import NotFoundError
from paysplit.common.schemas import BaseRequest
from paysplit.common.security import mask_identifier, mask_name
from paysplit.modules.admin.audit import record_read
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.dependencies import require_admin
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary import simulator_service as service
from paysplit.modules.salary.models import SimulatedPayIn
from paysplit.modules.splits import service as split_service
from paysplit.modules.wallets.models import Wallet
from paysplit.worker import Job, mask_email

Admin = Annotated[User, Depends(require_admin)]
Database = Annotated[Session, Depends(get_db)]


def require_simulator(request: Request, _admin: Admin) -> PaymentProvider:
    """The provider test pay-ins go through; 404 wherever they are not allowed."""
    allowed = request.app.state.settings.test_pay_in_provider
    provider: PaymentProvider = request.app.state.payment_provider
    if (
        allowed is None
        or provider.provider_name != allowed
        or (allowed == "paystack" and not getattr(provider, "test_mode", False))
    ):
        raise NotFoundError(code="SIMULATOR_DISABLED", message="Test pay-ins are unavailable.")
    return provider


PayInProvider = Annotated[PaymentProvider, Depends(require_simulator)]


router = APIRouter(
    prefix="/admin/simulated-pay-ins",
    tags=["Admin simulated pay-ins"],
    dependencies=[Depends(require_simulator)],
)


class CustomerResponse(BaseModel):
    id: UUID
    email_masked: str
    first_name: str
    last_name: str
    account_number_masked: str
    account_name: str | None
    bank_name: str | None
    currency: str


class RuleResponse(BaseModel):
    id: UUID
    name: str
    destination_type: str
    destination_name: str
    wallet_id: UUID | None
    beneficiary_id: UUID | None
    method: str
    value: str
    priority: int


class CustomerDetailResponse(CustomerResponse):
    rules: list[RuleResponse]


class Submission(BaseRequest):
    customer_id: UUID
    amount_kobo: int = Field(strict=True, gt=0, le=9_007_199_254_740_991)
    delay_seconds: int = Field(default=0, strict=True, ge=0, le=3600)


SplitStatus = Literal[
    "queued",
    "processing",
    "pending",
    "successful",
    "partially_completed",
    "failed",
    "not_executed",
]


class PayInResponse(BaseModel):
    reference: str
    customer_id: UUID
    admin_id: UUID
    account_number_masked: str
    amount_kobo: int
    status: str
    scheduled_at: datetime
    credited_at: datetime | None
    failure_code: str | None
    duplicate: bool
    split_status: SplitStatus | None


def customer_response(user: User, account: CollectionAccount) -> CustomerResponse:
    assert account.account_number is not None
    return CustomerResponse(
        id=user.id,
        email_masked=mask_email(user.email),
        first_name=mask_name(user.first_name),
        last_name=mask_name(user.last_name),
        account_number_masked=mask_identifier(account.account_number),
        account_name=mask_name(account.account_name) if account.account_name else None,
        bank_name=account.bank_name,
        currency=account.currency,
    )


def pay_in_response(
    session: Session, pay_in: SimulatedPayIn, *, duplicate: bool = False
) -> PayInResponse:
    split_status: SplitStatus | None = None
    if pay_in.status == "credited":
        payment = service.payment_of(session, pay_in)
        if payment is None:
            split_status = "queued"
        else:
            execution = split_service.execution_for_payment(session, payment.id)
            if execution is not None:
                split_status = cast(SplitStatus, execution.status)
            else:
                job = session.scalar(
                    select(Job).where(Job.idempotency_key == f"split:{payment.id}")
                )
                job_states: dict[str, SplitStatus] = {
                    "pending": "queued",
                    "processing": "processing",
                    "completed": "not_executed",
                    "dead_letter": "failed",
                }
                split_status = job_states.get(
                    job.status if job is not None else "pending", "queued"
                )
    return PayInResponse(
        reference=pay_in.reference,
        customer_id=pay_in.customer_id,
        admin_id=pay_in.admin_id,
        account_number_masked=mask_identifier(pay_in.account_number),
        amount_kobo=pay_in.amount_kobo,
        status=pay_in.status,
        scheduled_at=pay_in.scheduled_at,
        credited_at=pay_in.credited_at,
        failure_code=pay_in.failure_code,
        duplicate=duplicate,
        split_status=split_status,
    )


@router.get("/customers")
def list_customers(
    request: Request, admin: Admin, session: Database, provider: PayInProvider
) -> list[CustomerResponse]:
    query = service.eligible_customers_query(provider.provider_name).order_by(User.email, User.id)
    customers = [customer_response(user, account) for user, account in session.execute(query)]
    record_read(
        session,
        request,
        admin,
        "admin.simulator_customers_listed",
        target_type="user",
        metadata={"user_ids": [str(customer.id) for customer in customers]},
    )
    return customers


@router.get("/customers/{customer_id}")
def get_customer(
    customer_id: UUID,
    request: Request,
    admin: Admin,
    session: Database,
    provider: PayInProvider,
) -> CustomerDetailResponse:
    eligible = service.eligible_customer(session, customer_id, provider_name=provider.provider_name)
    if eligible is None:
        raise service.ineligible_customer()
    rules = session.execute(
        select(SplitRule, func.coalesce(Wallet.name, Beneficiary.name))
        .outerjoin(Wallet, Wallet.id == SplitRule.wallet_id)
        .outerjoin(Beneficiary, Beneficiary.id == SplitRule.beneficiary_id)
        .where(SplitRule.user_id == customer_id, SplitRule.status == "active")
        .order_by(SplitRule.priority, SplitRule.created_at, SplitRule.id)
    )
    detail = CustomerDetailResponse(
        **customer_response(*eligible).model_dump(),
        rules=[
            RuleResponse(
                id=rule.id,
                name=rule.name,
                destination_type=rule.destination_type,
                # A beneficiary is usually named after the person being paid.
                destination_name=(
                    mask_name(destination_name)
                    if rule.destination_type == "beneficiary"
                    else destination_name
                ),
                wallet_id=rule.wallet_id,
                beneficiary_id=rule.beneficiary_id,
                method=rule.method,
                value=str(rule.value),
                priority=rule.priority,
            )
            for rule, destination_name in rules
        ],
    )
    record_read(
        session,
        request,
        admin,
        "admin.simulator_customer_viewed",
        target_type="user",
        target_id=str(customer_id),
    )
    return detail


@router.post("", status_code=201)
def submit_pay_in(
    body: Submission,
    response: Response,
    admin: Admin,
    session: Database,
    provider: PayInProvider,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^\S+$")
    ],
) -> PayInResponse:
    pay_in, duplicate = service.register_pay_in(
        session,
        admin_id=admin.id,
        customer_id=body.customer_id,
        amount_kobo=body.amount_kobo,
        delay_seconds=body.delay_seconds,
        idempotency_key=idempotency_key,
        provider=provider,
    )
    session.commit()
    response.status_code = 200 if duplicate else (202 if pay_in.status == "scheduled" else 201)
    return pay_in_response(session, pay_in, duplicate=duplicate)


class PayInListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PayInResponse]


class PayInDetailResponse(PayInResponse):
    salary_payment_id: UUID | None
    split: dict[str, Any] | None


@router.get("")
def list_pay_ins(
    request: Request,
    admin: Admin,
    session: Database,
    customer_id: UUID | None = None,
    status: Literal["scheduled", "credited", "failed"] | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> PayInListResponse:
    """List simulated pay-in runs, newest first, optionally filtered."""
    query = select(SimulatedPayIn)
    if customer_id is not None:
        query = query.where(SimulatedPayIn.customer_id == customer_id)
    if status is not None:
        query = query.where(SimulatedPayIn.status == status)
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(
        query.order_by(SimulatedPayIn.created_at.desc(), SimulatedPayIn.reference)
        .limit(limit)
        .offset(offset)
    )
    page = PayInListResponse(
        total=total or 0,
        limit=limit,
        offset=offset,
        items=[pay_in_response(session, row) for row in rows],
    )
    record_read(
        session,
        request,
        admin,
        "admin.pay_ins_listed",
        target_type="user",
        target_id=str(customer_id) if customer_id else None,
        metadata={"user_ids": sorted({str(item.customer_id) for item in page.items})},
    )
    return page


@router.get("/{reference}")
def get_pay_in(
    reference: str, request: Request, admin: Admin, session: Database
) -> PayInDetailResponse:
    """Inspect one run: submitted and confirmed amount, each rule's outcome, remainder."""
    pay_in = service.get_request(session, reference)
    base = pay_in_response(session, pay_in)
    payment = service.payment_of(session, pay_in)
    split = None
    if payment is not None:
        execution = split_service.execution_for_payment(session, payment.id)
        if execution is not None:
            split = split_service.get_execution(
                session,
                execution_id=execution.id,
                owner_id=None,
                pii_encryption_key=request.app.state.settings.PII_ENCRYPTION_KEY,
            )
            for item in split["items"]:
                if item["destination_type"] == "beneficiary" and item["destination_name"]:
                    item["destination_name"] = mask_name(item["destination_name"])
    detail = PayInDetailResponse(
        **base.model_dump(),
        salary_payment_id=payment.id if payment is not None else None,
        split=split,
    )
    record_read(
        session,
        request,
        admin,
        "admin.pay_in_viewed",
        target_type="user",
        target_id=str(base.customer_id),
        metadata={"reference": base.reference},
    )
    return detail


@router.post("/{reference}/replay")
def replay_pay_in(
    reference: str, admin: Admin, session: Database, provider: PayInProvider
) -> PayInResponse:
    pay_in = service.get_request(session, reference, lock=True)
    duplicate = False
    if pay_in.status == "credited":
        duplicate = service.deliver_pay_in(session, pay_in, provider=provider) == "duplicate"
        audit_service.record(
            session,
            action="simulator.pay_in_replayed",
            actor_user_id=admin.id,
            actor_role="admin",
            target_type="simulated_pay_in",
            target_id=pay_in.reference,
            metadata={"duplicate": duplicate},
        )
        session.commit()
    return pay_in_response(session, pay_in, duplicate=duplicate)
