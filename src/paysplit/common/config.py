"""Fail-fast application configuration (E0-S2, AD-8)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment configuration. Fails fast if required vars are missing."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    APP_ENV: Literal["development", "test", "production"] = "development"
    APP_NAME: str = "PaySplit API"
    DEBUG: bool = False
    CORS_ORIGINS: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # Database (AD-8)
    DATABASE_URL: str = Field(min_length=1)
    DIRECT_DATABASE_URL: str | None = None

    # Error tracking. Blank leaves Sentry off.
    SENTRY_DSN: str = ""

    # Auth & JWT
    JWT_SECRET: str = Field(min_length=16)
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TTL_MINUTES: int = Field(default=15, ge=1, le=120)
    REFRESH_TOKEN_TTL_DAYS: int = Field(default=30, ge=1, le=90)
    EMAIL_VERIFY_TOKEN_TTL_MINUTES: int = Field(default=60, ge=5, le=1440)
    EMAIL_OTP_MAX_ATTEMPTS: int = Field(default=5, ge=1, le=20)
    PASSWORD_RESET_TOKEN_TTL_MINUTES: int = Field(default=30, ge=5, le=1440)
    FRONTEND_BASE_URL: str = "http://localhost:3000"
    PII_ENCRYPTION_KEY: str = Field(min_length=1)

    # KYC (Didit Sandbox)
    DIDIT_API_KEY: str = ""
    DIDIT_WEBHOOK_SECRET: str = ""
    DIDIT_BASE_URL: str = "https://verification.didit.me"
    DIDIT_WORKFLOW_ID: str = ""
    DIDIT_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0.0)

    # Payments
    PAYMENT_PROVIDER: Literal["auto", "simulator", "paystack"] = "auto"
    PAYOUT_FUNDING_MODE: Literal["simulator", "verified_funds"] = "simulator"
    PAYSTACK_SECRET_KEY: str = ""
    # Blank signs and verifies webhooks with PAYSTACK_SECRET_KEY, which Paystack requires.
    PAYSTACK_WEBHOOK_SECRET: str = ""
    PAYSTACK_BASE_URL: str = "https://api.paystack.co"
    PAYSTACK_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0.0)
    # Blank selects test-bank for sk_test_ keys and wema-bank otherwise.
    PAYSTACK_DVA_PREFERRED_BANK: str = ""
    # Test mode only: report beneficiary payouts as sent without calling Paystack.
    PAYSTACK_MOCK_TRANSFERS: bool = False

    # Email (Brevo)
    BREVO_API_KEY: str = Field(min_length=1)
    EMAIL_FROM: str = "PaySplit <no-reply@example.com>"

    # Rate Limiting (in-memory per-instance; AD-7)
    RATE_LIMIT_LOGIN_MAX: int = Field(default=5, ge=1)
    RATE_LIMIT_LOGIN_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_REGISTER_MAX: int = Field(default=5, ge=1)
    RATE_LIMIT_REGISTER_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_RESEND_MAX: int = Field(default=3, ge=1)
    RATE_LIMIT_RESEND_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_VERIFY_OTP_MAX: int = Field(default=10, ge=1)
    RATE_LIMIT_VERIFY_OTP_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_CHANGE_PASSWORD_MAX: int = Field(default=5, ge=1)
    RATE_LIMIT_CHANGE_PASSWORD_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_FORGOT_PASSWORD_MAX: int = Field(default=3, ge=1)
    RATE_LIMIT_FORGOT_PASSWORD_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_KYC_MAX: int = Field(default=10, ge=1)
    RATE_LIMIT_KYC_WINDOW_SECONDS: int = Field(default=3600, ge=1)
    RATE_LIMIT_EXPORT_MAX: int = Field(default=3, ge=1)
    RATE_LIMIT_EXPORT_WINDOW_SECONDS: int = Field(default=60, ge=1)

    # Worker
    RUN_EMBEDDED_WORKER: bool = True
    WORKER_POLL_MIN_SECONDS: float = Field(default=2.0, gt=0.0)
    WORKER_POLL_MAX_SECONDS: float = Field(default=60.0, gt=0.0)
    WORKER_MAX_ATTEMPTS: int = Field(default=5, ge=1)
    # A job still `processing` after this long is treated as abandoned by a stopped worker.
    # Keep it far above the slowest provider call.
    WORKER_JOB_LEASE_SECONDS: float = Field(default=600.0, ge=60.0)
    RECONCILIATION_INTERVAL_SECONDS: float = Field(default=300.0, gt=0.0)

    @field_validator("DATABASE_URL", "JWT_SECRET", "BREVO_API_KEY", "PII_ENCRYPTION_KEY")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("PII_ENCRYPTION_KEY")
    @classmethod
    def _validate_fernet_key(cls, value: str) -> str:
        try:
            Fernet(value.encode("utf-8"))
        except Exception as exc:
            raise ValueError("PII_ENCRYPTION_KEY must be a valid Fernet key") from exc
        return value

    @model_validator(mode="after")
    def _reject_production_simulator(self) -> Settings:
        if self.APP_ENV == "production" and self.PAYMENT_PROVIDER == "simulator":
            raise ValueError("The payment simulator is unavailable in production")
        if self.APP_ENV == "production" and self.PAYOUT_FUNDING_MODE == "simulator":
            raise ValueError("Simulator-funded payouts are unavailable in production")
        if self.PAYOUT_FUNDING_MODE == "verified_funds" and self.PAYMENT_PROVIDER != "paystack":
            raise ValueError("Verified-funds mode requires the Paystack payment provider")
        if self.PAYSTACK_MOCK_TRANSFERS:
            if self.APP_ENV == "production":
                raise ValueError("PAYSTACK_MOCK_TRANSFERS is unavailable in production")
            if not self.PAYSTACK_SECRET_KEY.startswith("sk_test_"):
                raise ValueError("PAYSTACK_MOCK_TRANSFERS requires an sk_test_ Paystack key")
        return self

    @property
    def payment_simulator_enabled(self) -> bool:
        return self.APP_ENV != "production" and self.PAYMENT_PROVIDER != "paystack"

    @property
    def test_pay_in_provider(self) -> Literal["simulator", "paystack"] | None:
        """Whose salary accounts an admin may send a test pay-in to; None means nobody's.

        Never in production. Under Paystack only a test (`sk_test_`) key qualifies.
        """
        if self.APP_ENV == "production":
            return None
        if self.PAYMENT_PROVIDER == "paystack":
            return "paystack" if self.PAYSTACK_SECRET_KEY.startswith("sk_test_") else None
        return "simulator" if self.PAYOUT_FUNDING_MODE == "simulator" else None

    @property
    def alembic_database_url(self) -> str:
        """Direct database URL for migrations, falling back to DATABASE_URL (AD-8)."""
        return self.DIRECT_DATABASE_URL or self.DATABASE_URL


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()  # type: ignore[call-arg]
