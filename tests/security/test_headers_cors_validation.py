"""Security tests for strict schema validation, headers, CORS, rate limits, and RBAC."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from tests.conftest import make_test_settings

from paysplit.common.db import get_db
from paysplit.common.security import create_access_token
from paysplit.main import create_app
from paysplit.modules.auth.models import User


class _DummySession:
    """Minimal session stub for non-DB security checks."""

    def get(self, _model: object, _pk: object) -> None:
        return None


def test_extra_forbid_and_error_envelope() -> None:
    app = create_app(make_test_settings())
    app.dependency_overrides[get_db] = lambda: _DummySession()
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/auth/register",
            json={
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.com",
                "password": "StrongPassword1",
                "confirm_password": "StrongPassword1",
                "role": "admin",
            },
        )
        assert resp.status_code == 422
        body = resp.json()
        assert body["error"]["code"] == "VALIDATION_ERROR"
        assert body["error"]["request_id"]


def test_security_headers_and_cors() -> None:
    app = create_app(make_test_settings(CORS_ORIGINS=["http://localhost:3000"]))
    with TestClient(app) as client:
        allowed = client.get("/health/live", headers={"Origin": "http://localhost:3000"})
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
        assert allowed.headers.get("x-content-type-options") == "nosniff"
        assert allowed.headers.get("x-frame-options") == "DENY"
        assert allowed.headers.get("referrer-policy") == "no-referrer"
        assert "x-request-id" in allowed.headers

        disallowed = client.get("/health/live", headers={"Origin": "https://evil.example"})
        assert disallowed.status_code == 200
        assert "access-control-allow-origin" not in disallowed.headers


class _AuthQuerySessionStub:
    """Session stub returning configurable User for RBAC/rate-limit tests without Postgres."""

    def __init__(self, user: User | None = None) -> None:
        self._user = user

    def get(self, _model: object, _pk: object) -> User | None:
        return self._user

    def scalars(self, _stmt: object) -> _AuthQuerySessionStub:
        return self

    def first(self) -> User | None:
        return self._user

    def add(self, _obj: object) -> None:
        return None

    def commit(self) -> None:
        return None


def test_rate_limit_429_and_rbac_401_403() -> None:
    settings = make_test_settings(RATE_LIMIT_LOGIN_MAX=2, RATE_LIMIT_LOGIN_WINDOW_SECONDS=60)
    app = create_app(settings)
    app.dependency_overrides[get_db] = lambda: _AuthQuerySessionStub(None)

    with TestClient(app) as client:
        r1 = client.post("/api/v1/auth/login", json={"email": "a@b.com", "password": "bad"})
        r2 = client.post("/api/v1/auth/login", json={"email": "a@b.com", "password": "bad"})
        r3 = client.post("/api/v1/auth/login", json={"email": "a@b.com", "password": "bad"})
        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r3.status_code == 429
        assert int(r3.headers["retry-after"]) >= 1

        # Unauthenticated protected route -> 401
        unauth = client.get("/api/v1/auth/me")
        assert unauth.status_code == 401

        # Non-admin customer calling /api/v1/admin/ping -> 403
        customer = User(
            id=uuid.uuid4(),
            email="customer@example.com",
            password_hash="x",
            first_name="C",
            last_name="U",
            role="user",
            email_verified_at=datetime.now(UTC),
            status="active",
        )
        app.dependency_overrides[get_db] = lambda: _AuthQuerySessionStub(customer)
        token = create_access_token(
            subject=str(customer.id),
            role="user",
            email_verified=True,
            secret=settings.JWT_SECRET,
        )
        forbidden = client.get(
            "/api/v1/admin/ping",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == "ADMIN_REQUIRED"
