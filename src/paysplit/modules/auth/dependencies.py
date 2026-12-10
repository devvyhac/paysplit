"""Route-level authentication and authorization dependencies (E1-S5, INV-14)."""

from __future__ import annotations

import uuid

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.orm import Session

from paysplit.common.config import Settings
from paysplit.common.db import get_db
from paysplit.common.errors import ForbiddenError, UnauthorizedError
from paysplit.common.security import decode_access_token
from paysplit.modules.auth.models import CLOSED_STATUS, User

bearer_scheme = HTTPBearer(auto_error=False)

PUBLIC_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/health/live"),
        ("GET", "/health/ready"),
        ("GET", "/openapi.json"),
        ("GET", "/docs"),
        ("GET", "/docs/oauth2-redirect"),
        ("GET", "/redoc"),
        ("POST", "/api/v1/auth/register"),
        ("POST", "/api/v1/auth/verify-email"),
        ("POST", "/api/v1/auth/verify-email-otp"),
        ("POST", "/api/v1/auth/resend-verification"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/logout"),
        ("POST", "/api/v1/auth/forgot-password"),
        ("POST", "/api/v1/auth/reset-password"),
        ("POST", "/api/v1/webhooks/kyc"),
        ("POST", "/api/v1/webhooks/payments"),
        ("POST", "/api/v1/webhooks/transfers"),
    }
)


def public_route() -> None:
    """Explicit dependency marker for intentionally unauthenticated routes."""
    return None


def _authenticated_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    session: Session,
    *,
    allow_inactive: bool,
) -> User:
    """Validate a Bearer JWT and return its user, optionally before route-level gating."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError(
            code="MISSING_TOKEN",
            message="Bearer authentication token is required.",
        )

    settings: Settings = request.app.state.settings
    payload = decode_access_token(
        credentials.credentials,
        secret=settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )

    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise UnauthorizedError(
            code="INVALID_TOKEN",
            message="Invalid access token subject.",
        ) from exc

    if request.url.path in (
        "/api/v1/splits/preview",
        "/api/v1/me/export",
        "/api/v1/dashboard",
        "/api/v1/balances",
        "/api/v1/transactions/statement",
    ):
        # These read several related rows and promise one consistent view.
        # Do this before the authentication SELECT starts the request transaction.
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
    user = session.get(User, user_id)
    if (
        user is None
        or user.status == CLOSED_STATUS
        or (not allow_inactive and user.status != "active")
    ):
        raise UnauthorizedError(
            code="INVALID_TOKEN",
            message="User account is unavailable.",
        )
    return user


def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_db),
) -> User:
    """Validate Bearer JWT and return the active User."""
    return _authenticated_user(request, credentials, session, allow_inactive=False)


def current_split_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_db),
) -> User:
    """Authenticate split requests so split-specific gates can return 403 for inactive users."""
    return _authenticated_user(request, credentials, session, allow_inactive=True)


def require_verified_email(user: User = Depends(current_user)) -> User:
    """Require an authenticated user whose email address has been verified."""
    if user.email_verified_at is None:
        raise ForbiddenError(
            code="EMAIL_NOT_VERIFIED",
            message="Please verify your email address before continuing.",
        )
    return user


def require_verified_split_email(user: User = Depends(current_split_user)) -> User:
    """Require verified email while leaving split eligibility to its 403 domain gate."""
    if user.email_verified_at is None:
        raise ForbiddenError(
            code="EMAIL_NOT_VERIFIED",
            message="Please verify your email address before continuing.",
        )
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    """Require an authenticated user with admin role."""
    if user.role != "admin":
        raise ForbiddenError(
            code="ADMIN_REQUIRED",
            message="Administrator privileges are required.",
        )
    return user
