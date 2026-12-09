"""`python -m paysplit.admin`: the only way to create or promote an admin."""

from __future__ import annotations

import getpass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _create_user

from paysplit import admin
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User

PASSWORD = "Sup3rSecretPass"


@pytest.fixture()
def settings(monkeypatch):
    settings = make_test_settings()
    monkeypatch.setattr(admin, "get_settings", lambda: settings)
    return settings


def _answer(monkeypatch, *passwords: str) -> None:
    names, secrets = iter(["Ada", "Admin"]), iter(passwords)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(names))
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: next(secrets))


def _client(settings, session_factory) -> TestClient:
    app = create_app(settings)
    app.state.session_factory = session_factory
    return TestClient(app)


def _ping(settings, session_factory, email: str, password: str = PASSWORD):
    with _client(settings, session_factory) as client:
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        return client.get("/api/v1/admin/ping", headers=headers)


def _user(session_factory, email: str) -> User | None:
    with session_factory() as session:
        return session.scalar(select(User).where(User.email == email))


def _actions(session_factory) -> list[str]:
    with session_factory() as session:
        return list(session.scalars(select(AuditLog.action).where(AuditLog.action.like("admin.%"))))


def test_created_admin_passes_the_admin_check(settings, pg_session_factory, monkeypatch, capsys):
    _answer(monkeypatch, PASSWORD, PASSWORD)
    assert admin.main([" Boss@Example.com "]) == 0

    output = capsys.readouterr()
    assert "Created admin boss@example.com." in output.out
    assert PASSWORD not in output.out + output.err
    assert _ping(settings, pg_session_factory, "boss@example.com").status_code == 200
    assert _actions(pg_session_factory) == ["admin.created"]


def test_promotion_keeps_the_password_and_is_repeatable(
    settings, pg_session_factory, monkeypatch, capsys
):
    _answer(monkeypatch, PASSWORD, PASSWORD)
    assert admin.main(["first@example.com"]) == 0
    with pg_session_factory() as session:
        session.scalar(select(User)).role = "user"
        session.commit()
    rejected = _ping(settings, pg_session_factory, "first@example.com")
    assert (rejected.status_code, rejected.json()["error"]["code"]) == (403, "ADMIN_REQUIRED")
    before = _user(pg_session_factory, "first@example.com").password_hash

    _answer(monkeypatch)  # any prompt would raise
    assert admin.main(["FIRST@example.com"]) == 0
    assert admin.main(["first@example.com"]) == 0

    assert "already an admin" in capsys.readouterr().out
    assert _user(pg_session_factory, "first@example.com").password_hash == before
    assert _ping(settings, pg_session_factory, "first@example.com").status_code == 200
    assert sorted(_actions(pg_session_factory)) == ["admin.created", "admin.promoted"]


@pytest.mark.parametrize(
    ("passwords", "message"),
    [((PASSWORD, "0therSecretPass"), "do not match"), (("weak", "weak"), "at least 8")],
)
def test_bad_password_creates_nothing_and_is_not_printed(
    settings, pg_session_factory, monkeypatch, capsys, passwords, message
):
    _answer(monkeypatch, *passwords)
    assert admin.main(["new@example.com"]) == 1

    output = capsys.readouterr()
    assert message in output.err
    assert not any(password in output.out + output.err for password in passwords)
    assert _user(pg_session_factory, "new@example.com") is None


@pytest.mark.parametrize(
    "changes", [{"email_verified_at": None}, {"status": "suspended"}, {"status": "disabled"}]
)
def test_unverified_or_inactive_accounts_are_not_promoted(settings, pg_session_factory, changes):
    created = _create_user(pg_session_factory, email="held@example.com")
    with pg_session_factory() as session:
        user = session.get(User, created.id)
        for name, value in changes.items():
            setattr(user, name, value)
        session.commit()

    assert admin.main(["held@example.com"]) == 1
    assert _user(pg_session_factory, "held@example.com").role == "user"
    assert _actions(pg_session_factory) == []


def test_registration_cannot_ask_for_a_role(settings, pg_session_factory):
    body = {
        "email": "sneaky@example.com",
        "password": PASSWORD,
        "confirm_password": PASSWORD,
        "first_name": "S",
        "last_name": "N",
        "role": "admin",
    }
    with _client(settings, pg_session_factory) as client:
        assert client.post("/api/v1/auth/register", json=body).status_code == 422
    assert _user(pg_session_factory, "sneaky@example.com") is None
