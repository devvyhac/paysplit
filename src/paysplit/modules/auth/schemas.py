"""Pydantic request and response schemas for authentication (INV-14, E12-S2)."""

from __future__ import annotations

import uuid

from pydantic import EmailStr, Field, model_validator

from paysplit.common.schemas import BaseRequest, BaseResponse


def _validate_password_strength(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if not any(ch.isupper() for ch in password):
        raise ValueError("Password must contain at least one uppercase letter.")
    if not any(ch.islower() for ch in password):
        raise ValueError("Password must contain at least one lowercase letter.")
    if not any(ch.isdigit() for ch in password):
        raise ValueError("Password must contain at least one digit.")
    return password


class RegisterRequest(BaseRequest):
    """Customer registration payload."""

    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def _check_passwords(self) -> RegisterRequest:
        _validate_password_strength(self.password)
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class VerifyEmailRequest(BaseRequest):
    """Email verification token submission."""

    token: str = Field(min_length=16, max_length=512)


class VerifyEmailOtpRequest(BaseRequest):
    """Email verification by the 6-digit code sent alongside the link."""

    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")


class ResendVerificationRequest(BaseRequest):
    """Resend email verification link."""

    email: EmailStr


class LoginRequest(BaseRequest):
    """Email and password login payload."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseRequest):
    """Refresh token rotation payload."""

    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(BaseRequest):
    """Logout payload revoking a refresh token."""

    refresh_token: str = Field(min_length=16, max_length=512)


class ForgotPasswordRequest(BaseRequest):
    """Initiate password reset flow."""

    email: EmailStr


class ResetPasswordRequest(BaseRequest):
    """Complete password reset with single-use token."""

    token: str = Field(min_length=16, max_length=512)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def _check_passwords(self) -> ResetPasswordRequest:
        _validate_password_strength(self.new_password)
        if self.new_password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class ChangePasswordRequest(BaseRequest):
    """Change the signed-in user's password."""

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def _check_passwords(self) -> ChangePasswordRequest:
        _validate_password_strength(self.new_password)
        if self.new_password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        if self.new_password == self.current_password:
            raise ValueError("New password must differ from the current password.")
        return self


class MessageResponse(BaseResponse):
    """Generic status message response."""

    message: str


class TokenPairResponse(BaseResponse):
    """Access JWT and rotating refresh token pair."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int


class VerifyEmailResponse(MessageResponse):
    session: TokenPairResponse | None = None


class UserSummaryResponse(BaseResponse):
    """Authenticated user summary."""

    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    role: str
    email_verified: bool
