"""FastAPI router for /api/v1/salary-account endpoints (E02-REQ-05)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session, sessionmaker

from paysplit.adapters.payment.port import PaymentProvider
from paysplit.common.db import get_db
from paysplit.modules.auth.dependencies import current_user, require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts import service
from paysplit.modules.collection_accounts.schemas import (
    SalaryAccountResponse,
    SalaryBalanceResponse,
)

router = APIRouter(prefix="/salary-account", tags=["Salary Account"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _session_factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.session_factory  # type: ignore[no-any-return]


def _payment_provider(request: Request) -> PaymentProvider:
    return request.app.state.payment_provider  # type: ignore[no-any-return]


@router.post("", response_model=SalaryAccountResponse)
def provision_salary_account(
    request: Request,
    response: Response,
    user: User = Depends(require_verified_email),
    db: Session = Depends(get_db),
) -> SalaryAccountResponse:
    """Idempotently provision a Paystack virtual Salary Collection Account."""
    db.expunge(user)
    db.rollback()
    result, created = service.provision_collection_account(
        _session_factory(request),
        payment_provider=_payment_provider(request),
        user=user,
        ip_address=_client_ip(request),
    )
    response.status_code = 201 if created else 200
    return result


@router.get("", response_model=SalaryAccountResponse)
def get_salary_account(
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> SalaryAccountResponse:
    """Fetch the authenticated user's Salary Collection Account details."""
    return service.get_collection_account(session, user=user)


@router.get("/balance", response_model=SalaryBalanceResponse)
def get_salary_balance(
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> SalaryBalanceResponse:
    """Return the authenticated user's ledger-backed salary balance in kobo."""
    return service.get_salary_balance(session, user=user)
