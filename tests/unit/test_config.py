"""Unit tests for fail-fast Settings configuration (E0-S2, E01-REQ-01, AD-8)."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from paysplit.common.config import Settings

_VALID_FERNET = Fernet.generate_key().decode("utf-8")


def test_missing_jwt_secret_aborts_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-test-123456")
    monkeypatch.setenv("PII_ENCRYPTION_KEY", _VALID_FERNET)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_missing_database_url_aborts_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("JWT_SECRET", "a-very-secure-jwt-secret-key-012345")
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-test-123456")
    monkeypatch.setenv("PII_ENCRYPTION_KEY", _VALID_FERNET)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_missing_brevo_api_key_aborts_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("JWT_SECRET", "a-very-secure-jwt-secret-key-012345")
    monkeypatch.setenv("PII_ENCRYPTION_KEY", _VALID_FERNET)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_invalid_or_missing_pii_encryption_key_aborts_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PII_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("JWT_SECRET", "a-very-secure-jwt-secret-key-012345")
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-test-123456")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]

    monkeypatch.setenv("PII_ENCRYPTION_KEY", "not-a-valid-fernet-key")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_alembic_database_url_uses_direct_url_when_set() -> None:
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg://u:p@ep-pooler.neon.tech/db",
        DIRECT_DATABASE_URL="postgresql+psycopg://u:p@ep-direct.neon.tech/db",
        JWT_SECRET="a-very-secure-jwt-secret-key-012345",
        BREVO_API_KEY="xkeysib-test-123456",
        PII_ENCRYPTION_KEY=_VALID_FERNET,
    )
    assert settings.alembic_database_url == "postgresql+psycopg://u:p@ep-direct.neon.tech/db"


def test_alembic_database_url_falls_back_to_database_url() -> None:
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg://u:p@localhost:5432/db",
        JWT_SECRET="a-very-secure-jwt-secret-key-012345",
        BREVO_API_KEY="xkeysib-test-123456",
        PII_ENCRYPTION_KEY=_VALID_FERNET,
    )
    assert settings.alembic_database_url == "postgresql+psycopg://u:p@localhost:5432/db"


def test_verified_funds_requires_provider_payment_mode() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            APP_ENV="test",
            PAYOUT_FUNDING_MODE="verified_funds",
            PAYMENT_PROVIDER="simulator",
            DATABASE_URL="postgresql+psycopg://u:p@localhost:5432/db",
            JWT_SECRET="a-very-secure-jwt-secret-key-012345",
            BREVO_API_KEY="xkeysib-test-123456",
            PII_ENCRYPTION_KEY=_VALID_FERNET,
        )
