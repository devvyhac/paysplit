"""Shared pytest fixtures for unit, integration, and security tests."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from paysplit import worker as _worker_models  # noqa: F401
from paysplit.common.config import Settings
from paysplit.common.db import Base, create_session_factory
from paysplit.modules.audit import models as _audit_models  # noqa: F401
from paysplit.modules.auth import models as _auth_models  # noqa: F401
from paysplit.modules.beneficiaries import models as _beneficiaries_models  # noqa: F401
from paysplit.modules.collection_accounts import models as _collection_models  # noqa: F401
from paysplit.modules.kyc import models as _kyc_models  # noqa: F401
from paysplit.modules.kyc.models import TransactionLimit
from paysplit.modules.ledger import models as _ledger_models  # noqa: F401
from paysplit.modules.notifications import models as _notification_models  # noqa: F401
from paysplit.modules.rules import models as _rules_models  # noqa: F401
from paysplit.modules.salary import models as _salary_models  # noqa: F401
from paysplit.modules.splits import models as _split_models  # noqa: F401
from paysplit.modules.splits.models import FundingMode
from paysplit.modules.users import models as _users_models  # noqa: F401
from paysplit.modules.wallets import models as _wallets_models  # noqa: F401
from paysplit.modules.webhooks import models as _webhooks_models  # noqa: F401

_DEFAULT_TEST_DB_URL = "postgresql+psycopg://paysplit:paysplit@localhost:5432/paysplit_test"
TEST_FERNET_KEY = Fernet.generate_key().decode("utf-8")


_LOCAL_DB_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _config_value(name: str) -> str | None:
    """Read a setting from the process environment, then from the repo's .env file."""
    if os.environ.get(name):
        return os.environ[name]
    env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if os.path.isfile(env_path):
        with open(env_path, encoding="utf-8") as fh:
            for line in fh.read().replace("\r", "").splitlines():
                key, sep, value = line.partition("=")
                if sep and key.strip() == name:
                    return value.strip().strip("\"'") or None
    return None


def _endpoint(url: str) -> tuple[str, str | None]:
    parsed = make_url(url)
    return (parsed.host or "").replace("-pooler", ""), parsed.database


def _resolve_test_db_url() -> str:
    """Return the database the tests may TRUNCATE, and refuse anything unsafe.

    Integration fixtures wipe every table. They never use DATABASE_URL. A non-local
    database needs ALLOW_REMOTE_TEST_DATABASE=1 and must not be an application database.
    """
    url = _config_value("TEST_DATABASE_URL") or _DEFAULT_TEST_DB_URL
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    parsed = make_url(url)
    if parsed.host not in _LOCAL_DB_HOSTS:
        if _config_value("ALLOW_REMOTE_TEST_DATABASE") != "1":
            pytest.exit(
                f"Refusing to run tests: TEST_DATABASE_URL host {parsed.host!r} is not local. "
                "Tests delete all data in their database. Use localhost Postgres, or set "
                "ALLOW_REMOTE_TEST_DATABASE=1 for a disposable remote test database.",
                returncode=2,
            )
        for name in ("DATABASE_URL", "DIRECT_DATABASE_URL"):
            app_url = _config_value(name)
            if app_url and _endpoint(app_url) == _endpoint(url):
                pytest.exit(
                    f"Refusing to run tests: TEST_DATABASE_URL is the same database as {name}.",
                    returncode=2,
                )
    return url


def make_test_settings(**overrides: Any) -> Settings:
    """Create a deterministic Settings object for tests."""
    defaults: dict[str, Any] = {
        "APP_ENV": "test",
        "DATABASE_URL": _resolve_test_db_url(),
        "JWT_SECRET": "test-jwt-secret-key-at-least-32-bytes-01",
        "PII_ENCRYPTION_KEY": TEST_FERNET_KEY,
        # Never inherit provider or funding mode from the developer's .env.
        "PAYMENT_PROVIDER": "auto",
        "PAYOUT_FUNDING_MODE": "simulator",
        "PAYSTACK_SECRET_KEY": "",
        "PAYSTACK_WEBHOOK_SECRET": "",
        "PAYSTACK_MOCK_TRANSFERS": False,
        "SENTRY_DSN": "",
        "DIDIT_API_KEY": "test-didit-api-key",
        "DIDIT_WEBHOOK_SECRET": "test-didit-webhook-secret",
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
                "TRUNCATE TABLE wallet_salary_requests, transfer_attempts, "
                "beneficiary_transfers, split_execution_items, split_execution_payments, "
                "split_executions, split_rules, "
                "beneficiaries, wallets, simulated_pay_ins, salary_payments, "
                "collection_accounts, "
                "ledger_entries, ledger_transactions, ledger_accounts, "
                "provider_events, kyc_events, kyc_verifications, "
                "user_profiles, notifications, email_logs, jobs, audit_logs, one_time_tokens, "
                "refresh_tokens, users RESTART IDENTITY CASCADE"
            )
        )
    with factory() as session:
        funding_mode = session.get(FundingMode, 1)
        if funding_mode is None:
            session.add(FundingMode(id=1, mode="simulator"))
        existing_tiers = set(session.scalars(select(TransactionLimit.tier)).all())
        defaults = [
            TransactionLimit(
                id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                tier="unverified",
                per_transfer_cap_kobo=0,
                daily_cap_kobo=0,
                monthly_cap_kobo=0,
                currency="NGN",
            ),
            TransactionLimit(
                id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
                tier="verified",
                per_transfer_cap_kobo=50_000_000,
                daily_cap_kobo=200_000_000,
                monthly_cap_kobo=1_000_000_000,
                currency="NGN",
            ),
        ]
        missing = [limit for limit in defaults if limit.tier not in existing_tiers]
        if missing:
            session.add_all(missing)
        session.commit()
    yield factory
