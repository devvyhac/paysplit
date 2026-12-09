"""Authentication business logic, token rotation, and outbox email queuing."""

from __future__ import annotations

import hmac
import html
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.common.config import Settings
from paysplit.common.errors import BadRequestError, UnauthorizedError
from paysplit.common.security import (
    create_access_token,
    generate_numeric_code,
    generate_opaque_token,
    hash_numeric_code,
    hash_password,
    hash_token,
    verify_password,
)
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.email_templates import render_verify_email
from paysplit.modules.auth.models import OneTimeToken, RefreshToken, User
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
    VerifyEmailOtpRequest,
    VerifyEmailRequest,
    VerifyEmailResponse,
)
from paysplit.worker import JOB_TYPE_SEND_EMAIL, enqueue_job

_DUMMY_ARGON2_HASH = hash_password("DummyPasswordForTiming123!")

_GENERIC_REGISTER_MSG = (
    "Registration received. If your email is eligible, a verification link and code have been sent."
)
_GENERIC_RESEND_MSG = "If your account requires verification, a new link and code have been sent."
_GENERIC_FORGOT_MSG = (
    "If an account exists for that email, password reset instructions have been sent."
)


def _new_verify_token(
    session: Session, *, settings: Settings, user: User, now: datetime
) -> tuple[str, str]:
    """Create an email_verify row holding both a link token and a 6-digit code."""
    raw_token = generate_opaque_token(32)
    code = generate_numeric_code(6)
    session.add(
        OneTimeToken(
            user_id=user.id,
            purpose="email_verify",
            token_hash=hash_token(raw_token),
            code_hash=hash_numeric_code(code, user_id=user.id, secret=settings.JWT_SECRET),
            expires_at=now + timedelta(minutes=settings.EMAIL_VERIFY_TOKEN_TTL_MINUTES),
        )
    )
    return raw_token, code


def _enqueue_verify_email(
    session: Session,
    *,
    settings: Settings,
    user: User,
    raw_token: str,
    code: str,
) -> None:
    verify_url = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/verify-email?token={raw_token}"
    html_body, text_body = render_verify_email(
        first_name=user.first_name,
        verify_url=verify_url,
        code=code,
        ttl_minutes=settings.EMAIL_VERIFY_TOKEN_TTL_MINUTES,
    )
    enqueue_job(
        session,
        job_type=JOB_TYPE_SEND_EMAIL,
        idempotency_key=f"email_verify:{user.id}:{hash_token(raw_token)[:16]}",
        payload={
            "user_id": str(user.id),
            "template": "email_verify",
            "to": user.email,
            "subject": "Verify your PaySplit email address",
            "html": html_body,
            "text": text_body,
        },
    )


def _enqueue_password_reset_email(
    session: Session,
    *,
    settings: Settings,
    user: User,
    raw_token: str,
) -> None:
    reset_url = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/reset-password?token={raw_token}"
    safe_name = html.escape(user.first_name)
    enqueue_job(
        session,
        job_type=JOB_TYPE_SEND_EMAIL,
        idempotency_key=f"password_reset:{user.id}:{hash_token(raw_token)[:16]}",
        payload={
            "user_id": str(user.id),
            "template": "password_reset",
            "to": user.email,
            "subject": "Reset your PaySplit password",
            "html": (
                f"<p>Hi {safe_name},</p>"
                f"<p>Reset your password using <a href='{reset_url}'>this link</a>.</p>"
            ),
            "text": f"Hi {user.first_name}, reset your PaySplit password: {reset_url}",
        },
    )


def _issue_token_pair(
    session: Session,
    *,
    settings: Settings,
    user: User,
    family_id: uuid.UUID,
) -> tuple[TokenPairResponse, RefreshToken]:
    now = datetime.now(UTC)
    raw_refresh = generate_opaque_token(32)
    refresh_row = RefreshToken(
        user_id=user.id,
        family_id=family_id,
        token_hash=hash_token(raw_refresh),
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS),
    )
    session.add(refresh_row)
    session.flush()

    access_token = create_access_token(
        subject=str(user.id),
        role=user.role,
        email_verified=user.email_verified_at is not None,
        secret=settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
        ttl_minutes=settings.JWT_ACCESS_TTL_MINUTES,
    )
    pair = TokenPairResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=settings.JWT_ACCESS_TTL_MINUTES * 60,
    )
    return pair, refresh_row


def register_user(
    session: Session,
    *,
    settings: Settings,
    payload: RegisterRequest,
    ip_address: str | None,
) -> MessageResponse:
    """Register a new user without revealing whether the email already exists."""
    normalized_email = str(payload.email).strip().lower()
    existing = session.scalars(
        select(User).where(func.lower(User.email) == normalized_email)
    ).first()

    if existing is not None:
        audit_service.record(
            session,
            action="auth.register_duplicate_attempt",
            actor_user_id=existing.id,
            actor_role=existing.role,
            target_type="user",
            target_id=str(existing.id),
            ip_address=ip_address,
        )
        session.commit()
        return MessageResponse(message=_GENERIC_REGISTER_MSG)

    now = datetime.now(UTC)
    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        first_name=payload.first_name,
        last_name=payload.last_name,
        role="user",
        status="active",
    )
    session.add(user)
    try:
        session.flush()
        raw_verify_token, code = _new_verify_token(session, settings=settings, user=user, now=now)
        _enqueue_verify_email(
            session, settings=settings, user=user, raw_token=raw_verify_token, code=code
        )
        audit_service.record(
            session,
            action="auth.register",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
        )
        session.commit()
    except IntegrityError:
        session.rollback()
    return MessageResponse(message=_GENERIC_REGISTER_MSG)


def verify_email(
    session: Session,
    *,
    settings: Settings,
    payload: VerifyEmailRequest,
    ip_address: str | None,
) -> VerifyEmailResponse:
    """Verify a user's email address with a single-use expiring token."""
    now = datetime.now(UTC)
    token_hash = hash_token(payload.token)
    token_row = session.scalars(
        select(OneTimeToken)
        .where(
            OneTimeToken.purpose == "email_verify",
            OneTimeToken.token_hash == token_hash,
        )
        .with_for_update()
    ).first()

    if token_row is None or token_row.used_at is not None or token_row.expires_at <= now:
        raise BadRequestError(
            code="INVALID_OR_EXPIRED_TOKEN",
            message="Verification token is invalid or has expired.",
        )

    return _complete_email_verification(
        session, settings=settings, token_row=token_row, ip_address=ip_address, now=now
    )


def verify_email_otp(
    session: Session,
    *,
    settings: Settings,
    payload: VerifyEmailOtpRequest,
    ip_address: str | None,
) -> VerifyEmailResponse:
    """Verify a user's email with the 6-digit code; limited wrong attempts per code."""
    invalid = BadRequestError(
        code="INVALID_OR_EXPIRED_CODE",
        message="Verification code is invalid or has expired.",
    )
    now = datetime.now(UTC)
    normalized_email = str(payload.email).strip().lower()
    user = session.scalars(select(User).where(func.lower(User.email) == normalized_email)).first()
    token_row = None
    if user is not None and user.status == "active":
        token_row = session.scalars(
            select(OneTimeToken)
            .where(
                OneTimeToken.user_id == user.id,
                OneTimeToken.purpose == "email_verify",
                OneTimeToken.code_hash.is_not(None),
                OneTimeToken.used_at.is_(None),
                OneTimeToken.expires_at > now,
            )
            .order_by(OneTimeToken.created_at.desc())
            .limit(1)
            .with_for_update()
        ).first()
    if user is None or token_row is None:
        # Spend comparable work so unknown emails are not distinguishable by timing.
        hash_numeric_code(payload.code, user_id=uuid.uuid4(), secret=settings.JWT_SECRET)
        raise invalid

    expected = hash_numeric_code(payload.code, user_id=user.id, secret=settings.JWT_SECRET)
    if not hmac.compare_digest(expected, token_row.code_hash or ""):
        token_row.failed_attempts += 1
        if token_row.failed_attempts >= settings.EMAIL_OTP_MAX_ATTEMPTS:
            token_row.used_at = now  # burn the code; the user must request a new one
        audit_service.record(
            session,
            action="auth.email_otp_failed",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
        )
        session.commit()
        raise invalid

    return _complete_email_verification(
        session, settings=settings, token_row=token_row, ip_address=ip_address, now=now
    )


def _complete_email_verification(
    session: Session,
    *,
    settings: Settings,
    token_row: OneTimeToken,
    ip_address: str | None,
    now: datetime,
) -> VerifyEmailResponse:
    user = session.get(User, token_row.user_id, with_for_update=True)
    if user is None or user.status != "active":
        raise BadRequestError(
            code="INVALID_OR_EXPIRED_TOKEN",
            message="Verification token is invalid or has expired.",
        )

    # Link and code live on one row, so using either consumes both.
    token_row.used_at = now
    pair = None
    if user.email_verified_at is None:
        user.email_verified_at = now
        if user.role == "user":
            pair, _ = _issue_token_pair(
                session, settings=settings, user=user, family_id=uuid.uuid4()
            )

    audit_service.record(
        session,
        action="auth.email_verified",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    session.commit()
    return VerifyEmailResponse(message="Email verified successfully.", session=pair)


def resend_verification(
    session: Session,
    *,
    settings: Settings,
    payload: ResendVerificationRequest,
    ip_address: str | None,
) -> MessageResponse:
    """Re-issue an email verification token if the user exists and is unverified."""
    normalized_email = str(payload.email).strip().lower()
    user = session.scalars(select(User).where(func.lower(User.email) == normalized_email)).first()

    if user is not None and user.status == "active" and user.email_verified_at is None:
        now = datetime.now(UTC)
        session.execute(
            update(OneTimeToken)
            .where(
                OneTimeToken.user_id == user.id,
                OneTimeToken.purpose == "email_verify",
                OneTimeToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        raw_verify_token, code = _new_verify_token(session, settings=settings, user=user, now=now)
        _enqueue_verify_email(
            session, settings=settings, user=user, raw_token=raw_verify_token, code=code
        )
        audit_service.record(
            session,
            action="auth.verification_resent",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
        )
        session.commit()

    return MessageResponse(message=_GENERIC_RESEND_MSG)


def login_user(
    session: Session,
    *,
    settings: Settings,
    payload: LoginRequest,
    ip_address: str | None,
) -> TokenPairResponse:
    """Authenticate a verified user and issue access + rotating refresh tokens."""
    normalized_email = str(payload.email).strip().lower()
    user = session.scalars(select(User).where(func.lower(User.email) == normalized_email)).first()

    if user is None:
        verify_password(payload.password, _DUMMY_ARGON2_HASH)
        raise UnauthorizedError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    if not verify_password(payload.password, user.password_hash) or user.status != "active":
        audit_service.record(
            session,
            action="auth.login_failed",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
        )
        session.commit()
        raise UnauthorizedError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    if user.email_verified_at is None:
        raise UnauthorizedError(
            code="EMAIL_NOT_VERIFIED",
            message="Email address must be verified before logging in.",
        )

    pair, _ = _issue_token_pair(
        session,
        settings=settings,
        user=user,
        family_id=uuid.uuid4(),
    )
    audit_service.record(
        session,
        action="auth.login",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    session.commit()
    return pair


def refresh_tokens(
    session: Session,
    *,
    settings: Settings,
    payload: RefreshRequest,
    ip_address: str | None,
) -> TokenPairResponse:
    """Rotate a refresh token; revoke the entire family_id if reuse is detected."""
    now = datetime.now(UTC)
    token_hash = hash_token(payload.refresh_token)
    token_row = session.scalars(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    ).first()

    if token_row is None:
        raise UnauthorizedError(
            code="INVALID_REFRESH_TOKEN",
            message="Invalid refresh token.",
        )

    if token_row.revoked_at is not None or token_row.replaced_by is not None:
        session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == token_row.family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        audit_service.record(
            session,
            action="auth.refresh_token_reuse_detected",
            actor_user_id=token_row.user_id,
            target_type="refresh_token_family",
            target_id=str(token_row.family_id),
            ip_address=ip_address,
        )
        session.commit()
        raise UnauthorizedError(
            code="REFRESH_TOKEN_REUSED",
            message="Refresh token reuse detected. All sessions in family revoked.",
        )

    if token_row.expires_at <= now:
        raise UnauthorizedError(
            code="EXPIRED_REFRESH_TOKEN",
            message="Refresh token has expired.",
        )

    user = session.get(User, token_row.user_id)
    if user is None or user.status != "active":
        raise UnauthorizedError(
            code="INVALID_REFRESH_TOKEN",
            message="User account is unavailable.",
        )

    pair, new_row = _issue_token_pair(
        session,
        settings=settings,
        user=user,
        family_id=token_row.family_id,
    )
    token_row.revoked_at = now
    token_row.replaced_by = new_row.id

    audit_service.record(
        session,
        action="auth.token_refreshed",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="refresh_token_family",
        target_id=str(token_row.family_id),
        ip_address=ip_address,
    )
    session.commit()
    return pair


def logout_user(
    session: Session,
    *,
    payload: LogoutRequest,
    ip_address: str | None,
) -> MessageResponse:
    """Revoke the active refresh token descended from the presented token."""
    token_hash = hash_token(payload.refresh_token)
    token_row = session.scalars(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    ).first()

    # Rotation locks its input row before linking a successor. Follow those links
    # under the same locks so a concurrent rotation either finishes first or
    # encounters the revocation.
    while token_row is not None and token_row.replaced_by is not None:
        token_row = session.get(RefreshToken, token_row.replaced_by, with_for_update=True)

    if token_row is not None and token_row.revoked_at is None:
        token_row.revoked_at = datetime.now(UTC)
        audit_service.record(
            session,
            action="auth.logout",
            actor_user_id=token_row.user_id,
            target_type="refresh_token",
            target_id=str(token_row.id),
            ip_address=ip_address,
        )
        session.commit()

    return MessageResponse(message="Logged out successfully.")


def forgot_password(
    session: Session,
    *,
    settings: Settings,
    payload: ForgotPasswordRequest,
    ip_address: str | None,
) -> MessageResponse:
    """Queue a password reset email without revealing whether the email exists."""
    normalized_email = str(payload.email).strip().lower()
    user = session.scalars(select(User).where(func.lower(User.email) == normalized_email)).first()

    if user is not None and user.status == "active":
        now = datetime.now(UTC)
        session.execute(
            update(OneTimeToken)
            .where(
                OneTimeToken.user_id == user.id,
                OneTimeToken.purpose == "password_reset",
                OneTimeToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        raw_reset_token = generate_opaque_token(32)
        session.add(
            OneTimeToken(
                user_id=user.id,
                purpose="password_reset",
                token_hash=hash_token(raw_reset_token),
                expires_at=now + timedelta(minutes=settings.PASSWORD_RESET_TOKEN_TTL_MINUTES),
            )
        )
        _enqueue_password_reset_email(
            session,
            settings=settings,
            user=user,
            raw_token=raw_reset_token,
        )
        audit_service.record(
            session,
            action="auth.password_reset_requested",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
        )
        session.commit()

    return MessageResponse(message=_GENERIC_FORGOT_MSG)


def reset_password(
    session: Session,
    *,
    payload: ResetPasswordRequest,
    ip_address: str | None,
) -> MessageResponse:
    """Reset user password with single-use token and revoke all active sessions."""
    now = datetime.now(UTC)
    token_hash = hash_token(payload.token)
    token_row = session.scalars(
        select(OneTimeToken)
        .where(
            OneTimeToken.purpose == "password_reset",
            OneTimeToken.token_hash == token_hash,
        )
        .with_for_update()
    ).first()

    if token_row is None or token_row.used_at is not None or token_row.expires_at <= now:
        raise BadRequestError(
            code="INVALID_OR_EXPIRED_TOKEN",
            message="Password reset token is invalid or has expired.",
        )

    user = session.get(User, token_row.user_id)
    if user is None or user.status != "active":
        raise BadRequestError(
            code="INVALID_OR_EXPIRED_TOKEN",
            message="Password reset token is invalid or has expired.",
        )

    user.password_hash = hash_password(payload.new_password)
    token_row.used_at = now
    session.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    audit_service.record(
        session,
        action="auth.password_reset_completed",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    session.commit()
    return MessageResponse(message="Password reset successfully.")


def change_password(
    session: Session,
    *,
    settings: Settings,
    user: User,
    payload: ChangePasswordRequest,
    ip_address: str | None,
) -> TokenPairResponse:
    """Change the password, end every session and start a new one for the caller."""
    session.refresh(user, with_for_update=True)

    if not verify_password(payload.current_password, user.password_hash):
        audit_service.record(
            session,
            action="auth.password_change_failed",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
        )
        session.commit()
        # Not a 401: the access token is valid, so clients must not try to refresh it.
        raise BadRequestError(
            code="INVALID_CURRENT_PASSWORD",
            message="Current password is incorrect.",
        )

    now = datetime.now(UTC)
    user.password_hash = hash_password(payload.new_password)
    active_tokens = (RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    # Lock first so an in-flight rotation commits before the update takes its
    # snapshot; otherwise the rotated successor would survive.
    session.execute(select(RefreshToken.id).where(*active_tokens).with_for_update())
    session.execute(update(RefreshToken).where(*active_tokens).values(revoked_at=now))
    session.execute(
        update(OneTimeToken)
        .where(
            OneTimeToken.user_id == user.id,
            OneTimeToken.purpose == "password_reset",
            OneTimeToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    pair, _ = _issue_token_pair(session, settings=settings, user=user, family_id=uuid.uuid4())
    audit_service.record(
        session,
        action="auth.password_changed",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    session.commit()
    return pair
