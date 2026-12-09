"""FastAPI router for /api/v1/me* endpoints (E01-REQ-04)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.errors import ErrorEnvelope
from paysplit.modules.auth.dependencies import current_user, require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.users import service
from paysplit.modules.users.schemas import (
    ExpectedSalaryDayRequest,
    ExpectedSalaryDayResponse,
    MeResponse,
    ProfileResponse,
    UpdateMeRequest,
    UpsertProfileRequest,
)

router = APIRouter(prefix="/me", tags=["Users"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("", response_model=MeResponse)
def get_me(
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> MeResponse:
    """Return the authenticated user's account and profile."""
    return service.get_me(session, user=user)


@router.patch("", response_model=MeResponse)
def update_me(
    payload: UpdateMeRequest,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> MeResponse:
    """Update basic profile name fields."""
    return service.update_me(
        session,
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.put("/profile", response_model=ProfileResponse)
def upsert_profile(
    payload: UpsertProfileRequest,
    request: Request,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> ProfileResponse:
    """Create or update country and phone profile (requires verified email)."""
    return service.upsert_profile(
        session,
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.put(
    "/expected-salary-day",
    response_model=ExpectedSalaryDayResponse,
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 422)},
)
def set_expected_salary_day(
    payload: ExpectedSalaryDayRequest,
    request: Request,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> ExpectedSalaryDayResponse:
    return service.set_expected_salary_day(
        session,
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )
