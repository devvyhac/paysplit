"""Route-level authentication and authorization dependencies (E1-S5, INV-14)."""

from __future__ import annotations

import uuid

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from paysplit.common.config import Settings
from paysplit.common.db import get_db
from paysplit.common.errors import ForbiddenError, UnauthorizedError
from paysplit.common.security import decode_access_token
from paysplit.modules.auth.models import User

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
        ("POST", "/api/v1/auth/resend-verification"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/logout"),
        ("POST", "/api/v1/auth/forgot-password"),
        ("POST", "/api/v1/auth/reset-password"),
        ("POST", "/api/v1/webhooks/kyc"),
        ("POST", "/api/v1/webhooks/payments"),
    }
)


def public_route() -> None:
    """Explicit dependency marker for intentionally unauthenticated routes."""
    return None


def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_db),
) -> User:
    """Validate Bearer JWT and return the active User."""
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

    user = session.get(User, user_id)
    if user is None or user.status != "active":
        raise UnauthorizedError(
            code="INVALID_TOKEN",
            message="User account is unavailable.",
        )
    return user


def require_verified_email(user: User = Depends(current_user)) -> User:
    """Require an authenticated user whose email address has been verified."""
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
