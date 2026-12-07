"""Shared pytest fixtures for unit, integration, and security tests."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from paysplit import worker as _worker_models  # noqa: F401
from paysplit.common.config import Settings
from paysplit.common.db import Base, create_session_factory
from paysplit.modules.audit import models as _audit_models  # noqa: F401
from paysplit.modules.auth import models as _auth_models  # noqa: F401

_DEFAULT_TEST_DB_URL = "postgresql+psycopg://paysplit:paysplit@localhost:5432/paysplit_test"


def _resolve_test_db_url() -> str:
    env_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if env_url:
        return env_url
    try:
        return Settings().DATABASE_URL  # type: ignore[call-arg]
    except ValidationError:
        return _DEFAULT_TEST_DB_URL


def make_test_settings(**overrides: Any) -> Settings:
    """Create a deterministic Settings object for tests."""
    defaults: dict[str, Any] = {
        "APP_ENV": "test",
        "DATABASE_URL": _resolve_test_db_url(),
        "JWT_SECRET": "test-jwt-secret-key-at-least-32-bytes-01",
        "BREVO_API_KEY": "xkeysib-test-dummy-key-0001",
        "EMAIL_FROM": "PaySplit <noreply@example.com>",
        "CORS_ORIGINS": ["http://localhost:3000"],
        "RATE_LIMIT_LOGIN_MAX": 5,
        "RATE_LIMIT_LOGIN_WINDOW_SECONDS": 60,
    }
    defaults.update(overrides)
    return Settings(**defaults)


@pytest.fixture(scope="session")
def pg_engine():
    """Provide a real PostgreSQL engine, skipping if Postgres is unavailable."""
    url = _resolve_test_db_url()
    engine = create_engine(
        url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
        future=True,
    )
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        engine.dispose()
        pytest.skip(f"PostgreSQL is unavailable for integration tests: {exc}")
        return

    managed_schema = not inspect(engine).has_table("users")
    if managed_schema:
        Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        if managed_schema:
            Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def pg_session_factory(pg_engine) -> Iterator[sessionmaker[Session]]:
    """Provide a clean-table Postgres sessionmaker for each integration test."""
    factory = create_session_factory(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE email_logs, jobs, audit_logs, one_time_tokens, "
                "refresh_tokens, users RESTART IDENTITY CASCADE"
            )
        )
    yield factory
