"""FastAPI routers for GET /api/v1/dashboard and /api/v1/balances (E05-REQ-01)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.errors import ErrorEnvelope
from paysplit.modules.auth.dependencies import require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.dashboard import service

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])
balances_router = APIRouter(prefix="/balances", tags=["Dashboard"])


@router.get(
    "",
    response_model=service.DashboardResponse,
    responses={code: {"model": ErrorEnvelope} for code in (401, 403)},
)
def get_dashboard(
    response: Response,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> service.DashboardResponse:
    """Return the caller's salary, allocation and wallet figures in integer kobo."""
    response.headers["Cache-Control"] = "no-store"
    return service.get_dashboard(session, user=user)


@balances_router.get(
    "",
    response_model=service.BalancesResponse,
    responses={code: {"model": ErrorEnvelope} for code in (401, 403)},
)
def get_balances(
    response: Response,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> service.BalancesResponse:
    """Return the caller's salary-account and wallet balances in integer kobo."""
    response.headers["Cache-Control"] = "no-store"
    return service.get_balances(session, user=user)
