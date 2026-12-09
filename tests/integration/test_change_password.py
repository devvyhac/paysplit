"""Real-Postgres tests for changing the signed-in user's password."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings

from paysplit.common.db import get_db
from paysplit.common.security import hash_password
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User

URL = "/api/v1/auth/change-password"
EMAIL = "ada@example.com"
OLD = "OldPassword1"
NEW = "NewPassword2"


@pytest.fixture()
def client(pg_session_factory: sessionmaker[Session]):
    app = create_app(make_test_settings())

    def _override_db():
        with pg_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    with pg_session_factory() as session:
        session.add(
            User(
                email=EMAIL,
                first_name="Ada",
                last_name="Lovelace",
                password_hash=hash_password(OLD),
                email_verified_at=datetime.now(UTC),
            )
        )
        session.commit()
    with TestClient(app) as test_client:
        yield test_client


def _login(client: TestClient, password: str) -> Any:
    return client.post("/api/v1/auth/login", json={"email": EMAIL, "password": password})


def _auth(pair: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {pair['access_token']}"}


def _body(current: str = OLD, new: str = NEW, confirm: str | None = None) -> dict[str, str]:
    return {"current_password": current, "new_password": new, "confirm_password": confirm or new}


def _refresh(client: TestClient, pair: dict[str, Any]) -> int:
    response = client.post("/api/v1/auth/refresh", json={"refresh_token": pair["refresh_token"]})
    return response.status_code


def test_change_password_replaces_every_session(
    client: TestClient, pg_session_factory: sessionmaker[Session]
) -> None:
    this_device = _login(client, OLD).json()
    other_device = _login(client, OLD).json()

    response = client.post(URL, json=_body(), headers=_auth(this_device))

    assert response.status_code == 200
    fresh = response.json()
    assert _refresh(client, fresh) == 200
    assert _refresh(client, this_device) == 401
    assert _refresh(client, other_device) == 401
    assert _login(client, OLD).status_code == 401
    assert _login(client, NEW).status_code == 200
    with pg_session_factory() as session:
        assert "auth.password_changed" in session.scalars(select(AuditLog.action)).all()


def test_wrong_current_password_changes_nothing(
    client: TestClient, pg_session_factory: sessionmaker[Session]
) -> None:
    pair = _login(client, OLD).json()

    response = client.post(URL, json=_body(current="WrongPassword1"), headers=_auth(pair))

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_CURRENT_PASSWORD"
    assert _refresh(client, pair) == 200
    assert _login(client, OLD).status_code == 200
    with pg_session_factory() as session:
        assert "auth.password_change_failed" in session.scalars(select(AuditLog.action)).all()


@pytest.mark.parametrize(
    "body",
    [
        _body(new="weakpassword"),
        _body(confirm="Different3Password"),
        _body(new=OLD),
    ],
    ids=["weak", "mismatch", "unchanged"],
)
def test_invalid_new_password_is_rejected(client: TestClient, body: dict[str, str]) -> None:
    pair = _login(client, OLD).json()

    response = client.post(URL, json=body, headers=_auth(pair))

    assert response.status_code == 422
    assert _login(client, OLD).status_code == 200


def test_change_password_requires_sign_in(client: TestClient) -> None:
    assert client.post(URL, json=_body()).status_code == 401


def test_change_password_is_rate_limited(client: TestClient) -> None:
    headers = _auth(_login(client, OLD).json())
    wrong = _body(current="WrongPassword1")

    statuses = [client.post(URL, json=wrong, headers=headers).status_code for _ in range(6)]

    assert statuses == [400] * 5 + [429]
