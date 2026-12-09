"""FastAPI router for /api/v1/auth/* endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from paysplit.common.config import Settings
from paysplit.common.db import get_db
from paysplit.common.rate_limit import rate_limit
from paysplit.modules.auth import service
from paysplit.modules.auth.dependencies import (
    current_user,
    public_route,
    require_admin,
    require_verified_email,
)
from paysplit.modules.auth.models import User
from paysplit.modules.auth.schemas import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    TokenPairResponse,
    UserSummaryResponse,
    VerifyEmailOtpRequest,
    VerifyEmailRequest,
    VerifyEmailResponse,
)

router = APIRouter(prefix="/auth", tags=["Auth"])
admin_router = APIRouter(prefix="/admin", tags=["Admin"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


@router.post(
    "/register",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(public_route),
        Depends(
            rate_limit(
                "register",
                max_attr="RATE_LIMIT_REGISTER_MAX",
                window_attr="RATE_LIMIT_REGISTER_WINDOW_SECONDS",
            )
        ),
    ],
)
def register(
    payload: RegisterRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> MessageResponse:
    """Register a new customer account."""
    return service.register_user(
        session,
        settings=_settings(request),
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/verify-email",
    response_model=VerifyEmailResponse,
    dependencies=[Depends(public_route)],
)
def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> VerifyEmailResponse:
    """Verify email address and start a session for a newly verified customer."""
    return service.verify_email(
        session,
        settings=_settings(request),
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/verify-email-otp",
    response_model=VerifyEmailResponse,
    dependencies=[
        Depends(public_route),
        Depends(
            rate_limit(
                "verify_otp",
                max_attr="RATE_LIMIT_VERIFY_OTP_MAX",
                window_attr="RATE_LIMIT_VERIFY_OTP_WINDOW_SECONDS",
            )
        ),
    ],
)
def verify_email_otp(
    payload: VerifyEmailOtpRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> VerifyEmailResponse:
    """Verify email with the 6-digit code and start a session for a newly verified customer."""
    return service.verify_email_otp(
        session,
        settings=_settings(request),
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/resend-verification",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(public_route),
        Depends(
            rate_limit(
                "resend",
                max_attr="RATE_LIMIT_RESEND_MAX",
                window_attr="RATE_LIMIT_RESEND_WINDOW_SECONDS",
            )
        ),
    ],
)
def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> MessageResponse:
    """Resend email verification link."""
    return service.resend_verification(
        session,
        settings=_settings(request),
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/login",
    response_model=TokenPairResponse,
    dependencies=[
        Depends(public_route),
        Depends(
            rate_limit(
                "login",
                max_attr="RATE_LIMIT_LOGIN_MAX",
                window_attr="RATE_LIMIT_LOGIN_WINDOW_SECONDS",
            )
        ),
    ],
)
def login(
    payload: LoginRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> TokenPairResponse:
    """Authenticate with email and password."""
    return service.login_user(
        session,
        settings=_settings(request),
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    dependencies=[Depends(public_route)],
)
def refresh(
    payload: RefreshRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> TokenPairResponse:
    """Rotate refresh token and return a new token pair."""
    return service.refresh_tokens(
        session,
        settings=_settings(request),
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/logout",
    response_model=MessageResponse,
    dependencies=[Depends(public_route)],
)
def logout(
    payload: LogoutRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> MessageResponse:
    """Revoke a refresh token."""
    return service.logout_user(
        session,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(public_route),
        Depends(
            rate_limit(
                "forgot_password",
                max_attr="RATE_LIMIT_FORGOT_PASSWORD_MAX",
                window_attr="RATE_LIMIT_FORGOT_PASSWORD_WINDOW_SECONDS",
            )
        ),
    ],
)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> MessageResponse:
    """Request a password reset email."""
    return service.forgot_password(
        session,
        settings=_settings(request),
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    dependencies=[Depends(public_route)],
)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> MessageResponse:
    """Reset password using a single-use token."""
    return service.reset_password(
        session,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post(
    "/change-password",
    response_model=TokenPairResponse,
    dependencies=[
        Depends(
            rate_limit(
                "change_password",
                max_attr="RATE_LIMIT_CHANGE_PASSWORD_MAX",
                window_attr="RATE_LIMIT_CHANGE_PASSWORD_WINDOW_SECONDS",
            )
        ),
    ],
)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> TokenPairResponse:
    """Change the signed-in user's password and replace all of their sessions."""
    return service.change_password(
        session,
        settings=_settings(request),
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.get("/me", response_model=UserSummaryResponse)
def get_me(user: User = Depends(current_user)) -> UserSummaryResponse:
    """Return the authenticated user's summary."""
    return UserSummaryResponse(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        role=user.role,
        email_verified=user.email_verified_at is not None,
    )


@admin_router.get("/ping", response_model=MessageResponse)
def admin_ping(_admin: User = Depends(require_admin)) -> MessageResponse:
    """Admin-only health/authorization check."""
    return MessageResponse(message="admin ok")
