"""FastAPI router for /api/v1/me* endpoints (E01-REQ-04)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.errors import ErrorEnvelope
from paysplit.common.rate_limit import rate_limit
from paysplit.modules.auth.dependencies import current_user, require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.users import closure, export, service
from paysplit.modules.users.schemas import (
    CloseAccountRequest,
    CloseAccountResponse,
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


@router.get(
    "/export",
    response_model=export.DataExport,
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 429)},
    dependencies=[
        Depends(
            rate_limit(
                "data_export",
                max_attr="RATE_LIMIT_EXPORT_MAX",
                window_attr="RATE_LIMIT_EXPORT_WINDOW_SECONDS",
            )
        ),
    ],
)
def export_my_data(
    request: Request,
    response: Response,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> export.DataExport:
    """Download the caller's own data as JSON, with account numbers masked."""
    data = export.build_export(session, user=user, ip_address=_client_ip(request))
    filename = export.export_filename(data.generated_at)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Cache-Control"] = "no-store"
    return data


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


@router.post(
    "/close-account",
    response_model=CloseAccountResponse,
    responses={code: {"model": ErrorEnvelope} for code in (400, 401, 403, 409, 429)},
    dependencies=[
        Depends(
            # A password check, so it is limited like changing the password.
            rate_limit(
                "close_account",
                max_attr="RATE_LIMIT_CHANGE_PASSWORD_MAX",
                window_attr="RATE_LIMIT_CHANGE_PASSWORD_WINDOW_SECONDS",
            )
        ),
    ],
)
def close_account(
    payload: CloseAccountRequest,
    request: Request,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> CloseAccountResponse:
    """Close the caller's account: sign-in is disabled and financial records are kept."""
    return closure.close_account(
        session, user=user, payload=payload, ip_address=_client_ip(request)
    )
