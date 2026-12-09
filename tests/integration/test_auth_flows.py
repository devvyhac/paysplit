"""Real-Postgres tests for health, auth, token family revocation, audit, and outbox."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings

from paysplit.adapters.email.port import EmailMessage, EmailProvider, EmailSendResult
from paysplit.common.db import get_db
from paysplit.common.security import generate_opaque_token, hash_password, hash_token
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import OneTimeToken, RefreshToken, User
from paysplit.worker import EmailLog, Job, run_once


class _RecordingEmailProvider(EmailProvider):
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> EmailSendResult:
        self.sent.append(message)
        return EmailSendResult(provider="resend", provider_message_id=f"msg_{len(self.sent)}")


def _make_client(pg_session_factory: sessionmaker[Session]) -> tuple[TestClient, object]:
    settings = make_test_settings()
    app = create_app(settings)

    def _override_db():
        session = pg_session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app), app


def test_health_ready_ok_and_503_when_db_down(pg_session_factory: sessionmaker[Session]) -> None:
    client, app = _make_client(pg_session_factory)
    with client:
        ok = client.get("/health/ready")
        assert ok.status_code == 200
        assert ok.json() == {"status": "ready"}

    # Point engine to unreachable port to verify 503 error envelope
    down_settings = make_test_settings(
        DATABASE_URL="postgresql+psycopg://bad:bad@127.0.0.1:59999/bad"
    )
    down_app = create_app(down_settings)
    with TestClient(down_app) as down_client:
        resp = down_client.get("/health/ready")
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
        assert "request_id" in resp.json()["error"]
    app.state.engine.dispose()


def test_full_auth_lifecycle_and_refresh_family_revocation(
    pg_session_factory: sessionmaker[Session],
) -> None:
    client, app = _make_client(pg_session_factory)
    with client:
        # 1. Register new user
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "Ada@Example.com",
                "password": "StrongPassword1",
                "confirm_password": "StrongPassword1",
            },
        )
        assert reg.status_code == 202

        # Duplicate email returns identical generic response
        dup = client.post(
            "/api/v1/auth/register",
            json={
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.com",
                "password": "StrongPassword1",
                "confirm_password": "StrongPassword1",
            },
        )
        assert dup.status_code == 202
        assert dup.json() == reg.json()

        # 2. Unverified login is rejected with 401
        unverified_login = client.post(
            "/api/v1/auth/login",
            json={"email": "ada@example.com", "password": "StrongPassword1"},
        )
        assert unverified_login.status_code == 401

        # 3. Worker dispatches queued verification email
        provider = _RecordingEmailProvider()
        processed = run_once(pg_session_factory, provider)
        assert processed == 1
        assert len(provider.sent) == 1
        verify_url = provider.sent[0].text.split(": ", 1)[1].strip()
        raw_verify_token = verify_url.split("token=", 1)[1]

        with pg_session_factory() as session:
            job = session.scalars(select(Job)).first()
            assert job is not None and job.status == "completed"
            email_log = session.scalars(select(EmailLog)).first()
            assert email_log is not None and email_log.recipient_masked == "a***@example.com"

        # 4. Verify email
        ver = client.post("/api/v1/auth/verify-email", json={"token": raw_verify_token})
        assert ver.status_code == 200
        verification_session = ver.json()["session"]
        verified_user = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {verification_session['access_token']}"},
        )
        assert verified_user.status_code == 200
        assert verified_user.json()["email_verified"] is True

        # Reusing verification token fails with 400
        ver_reuse = client.post("/api/v1/auth/verify-email", json={"token": raw_verify_token})
        assert ver_reuse.status_code == 400

        # 5. Login succeeds and returns access + refresh tokens
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": "ada@example.com", "password": "StrongPassword1"},
        )
        assert login_resp.status_code == 200
        tokens1 = login_resp.json()

        # Access /me with Bearer token
        me_resp = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tokens1['access_token']}"},
        )
        assert me_resp.status_code == 200
        assert me_resp.json()["email"] == "ada@example.com"

        # 6. Refresh rotates token
        ref_resp = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": tokens1["refresh_token"]},
        )
        assert ref_resp.status_code == 200
        tokens2 = ref_resp.json()
        assert tokens2["refresh_token"] != tokens1["refresh_token"]

        # 7. Reusing old rotated refresh token revokes the ENTIRE family
        reuse_resp = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": tokens1["refresh_token"]},
        )
        assert reuse_resp.status_code == 401
        assert reuse_resp.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"

        # Now tokens2["refresh_token"] is ALSO revoked
        after_revocation = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": tokens2["refresh_token"]},
        )
        assert after_revocation.status_code == 401

        # 8. Forgot + reset password revokes all active sessions
        login2 = client.post(
            "/api/v1/auth/login",
            json={"email": "ada@example.com", "password": "StrongPassword1"},
        ).json()

        forgot = client.post("/api/v1/auth/forgot-password", json={"email": "ada@example.com"})
        assert forgot.status_code == 202
        assert run_once(pg_session_factory, provider) == 1
        reset_url = provider.sent[1].text.split(": ", 1)[1].strip()
        raw_reset_token = reset_url.split("token=", 1)[1]

        reset = client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": raw_reset_token,
                "new_password": "NewStrongPassword2",
                "confirm_password": "NewStrongPassword2",
            },
        )
        assert reset.status_code == 200

        # Active refresh token from login2 is now revoked
        revoked_after_reset = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": login2["refresh_token"]},
        )
        assert revoked_after_reset.status_code == 401

        # New password works
        new_login = client.post(
            "/api/v1/auth/login",
            json={"email": "ada@example.com", "password": "NewStrongPassword2"},
        )
        assert new_login.status_code == 200

        # Logout revokes token
        logout_resp = client.post(
            "/api/v1/auth/logout",
            json={"refresh_token": new_login.json()["refresh_token"]},
        )
        assert logout_resp.status_code == 200

        with pg_session_factory() as session:
            actions = set(session.scalars(select(AuditLog.action)).all())
            assert "auth.register" in actions
            assert "auth.email_verified" in actions
            assert "auth.login" in actions
            assert "auth.refresh_token_reuse_detected" in actions
            assert "auth.password_reset_completed" in actions
            assert "auth.logout" in actions
    app.state.engine.dispose()


def test_logout_with_rotated_token_revokes_latest_successor_only_in_its_family(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory.begin() as session:
        session.add(
            User(
                email="logout-race@example.com",
                first_name="Ada",
                last_name="Lovelace",
                password_hash=hash_password("StrongPassword1"),
                email_verified_at=datetime.now(UTC),
                status="active",
            )
        )

    client, app = _make_client(pg_session_factory)
    with client:
        credentials = {"email": "logout-race@example.com", "password": "StrongPassword1"}

        def login() -> str:
            response = client.post("/api/v1/auth/login", json=credentials)
            assert response.status_code == 200
            return response.json()["refresh_token"]

        def refresh(token: str):
            return client.post("/api/v1/auth/refresh", json={"refresh_token": token})

        original = login()
        other_session = login()
        first = refresh(original)
        assert first.status_code == 200
        second = refresh(first.json()["refresh_token"])
        assert second.status_code == 200

        # Refresh has committed, but the browser still submits its original token.
        for _ in range(2):
            logout = client.post("/api/v1/auth/logout", json={"refresh_token": original})
            assert logout.status_code == 200

        assert refresh(second.json()["refresh_token"]).status_code == 401
        assert refresh(other_session).status_code == 200
    app.state.engine.dispose()


def test_audit_log_append_only_trigger_if_installed(
    pg_session_factory: sessionmaker[Session],
) -> None:
    with pg_session_factory() as session:
        session.add(
            AuditLog(
                id=uuid.uuid4(),
                action="test.immutable",
                metadata_json={"ok": True},
            )
        )
        session.commit()

        # Check if trigger exists (present when migrated via Alembic)
        has_trigger = session.execute(
            text("SELECT 1 FROM pg_trigger WHERE tgname = 'trg_audit_logs_immutable'")
        ).first()
        if has_trigger:
            with pytest.raises(DBAPIError):
                session.execute(update(AuditLog).values(action="tampered"))
            session.rollback()
            with pytest.raises(DBAPIError):
                session.execute(delete(AuditLog))
            session.rollback()


def test_argon2_hash_and_hashed_tokens_in_db(
    pg_session_factory: sessionmaker[Session],
) -> None:
    raw = generate_opaque_token()
    with pg_session_factory() as session:
        user = User(
            email="bob@example.com",
            password_hash=hash_password("BobPass123!"),
            first_name="Bob",
            last_name="Builder",
        )
        session.add(user)
        session.flush()
        now = datetime.now(UTC)
        session.add(
            OneTimeToken(
                user_id=user.id,
                purpose="email_verify",
                token_hash=hash_token(raw),
                expires_at=user.created_at or now,
            )
        )
        session.add(
            RefreshToken(
                user_id=user.id,
                family_id=uuid.uuid4(),
                token_hash=hash_token(raw + "r"),
                expires_at=now,
            )
        )
        session.commit()
        assert user.password_hash.startswith("$argon2")


def _register_and_get_email(client: TestClient, factory: sessionmaker[Session], email: str):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "Ngozi",
            "last_name": "Eze",
            "email": email,
            "password": "StrongPassword1",
            "confirm_password": "StrongPassword1",
        },
    )
    assert reg.status_code == 202
    provider = _RecordingEmailProvider()
    assert run_once(factory, provider) == 1
    return provider.sent[0]


def test_register_rejects_mismatched_confirm_and_has_no_phone_field(
    pg_session_factory: sessionmaker[Session],
) -> None:
    client, _app = _make_client(pg_session_factory)
    body = {
        "first_name": "Ngozi",
        "last_name": "Eze",
        "email": "ngozi.nophone@example.com",
        "password": "StrongPassword1",
        "confirm_password": "StrongPassword1",
    }
    with client:
        bad = client.post(
            "/api/v1/auth/register", json={**body, "confirm_password": "StrongPassword2"}
        )
        assert bad.status_code == 422
        phone = client.post("/api/v1/auth/register", json={**body, "phone": "+2348031234567"})
        assert phone.status_code == 422
        ok = client.post("/api/v1/auth/register", json=body)
        assert ok.status_code == 202


def test_verification_email_has_html_link_and_code(
    pg_session_factory: sessionmaker[Session],
) -> None:
    import re

    client, _app = _make_client(pg_session_factory)
    with client:
        msg = _register_and_get_email(client, pg_session_factory, "ngozi.mail@example.com")
    code = re.search(r"code is (\d{6})", msg.text).group(1)
    assert "verify-email?token=" in msg.text
    assert "<table" in msg.html and "Verify email" in msg.html
    assert all(f">{d}</td>" in msg.html for d in set(code))


def test_verify_email_with_otp_returns_session_and_consumes_link(
    pg_session_factory: sessionmaker[Session],
) -> None:
    import re

    client, _app = _make_client(pg_session_factory)
    email = "ngozi.otp@example.com"
    with client:
        msg = _register_and_get_email(client, pg_session_factory, email)
        code = re.search(r"code is (\d{6})", msg.text).group(1)
        raw_token = msg.text.split(": ", 1)[1].strip().split("token=", 1)[1]

        wrong = "000000" if code != "000000" else "111111"
        bad = client.post("/api/v1/auth/verify-email-otp", json={"email": email, "code": wrong})
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_OR_EXPIRED_CODE"
        malformed = client.post(
            "/api/v1/auth/verify-email-otp", json={"email": email, "code": "12"}
        )
        assert malformed.status_code == 422

        ok = client.post(
            "/api/v1/auth/verify-email-otp", json={"email": email.upper(), "code": code}
        )
        assert ok.status_code == 200
        access = ok.json()["session"]["access_token"]
        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
        assert me.json()["email_verified"] is True

        # code and link are single-use together
        again = client.post("/api/v1/auth/verify-email-otp", json={"email": email, "code": code})
        assert again.status_code == 400
        link = client.post("/api/v1/auth/verify-email", json={"token": raw_token})
        assert link.status_code == 400


def test_otp_burns_after_max_failed_attempts(
    pg_session_factory: sessionmaker[Session],
) -> None:
    import re

    client, app = _make_client(pg_session_factory)
    email = "ngozi.burn@example.com"
    with client:
        msg = _register_and_get_email(client, pg_session_factory, email)
        code = re.search(r"code is (\d{6})", msg.text).group(1)
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(app.state.settings.EMAIL_OTP_MAX_ATTEMPTS):
            assert (
                client.post(
                    "/api/v1/auth/verify-email-otp", json={"email": email, "code": wrong}
                ).status_code
                == 400
            )
        # Even the right code no longer works once burned.
        late = client.post("/api/v1/auth/verify-email-otp", json={"email": email, "code": code})
        assert late.status_code == 400


def test_otp_for_unknown_email_is_generic_400(
    pg_session_factory: sessionmaker[Session],
) -> None:
    client, _app = _make_client(pg_session_factory)
    with client:
        res = client.post(
            "/api/v1/auth/verify-email-otp",
            json={"email": "nobody@example.com", "code": "123456"},
        )
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "INVALID_OR_EXPIRED_CODE"


def test_patch_me_sets_and_updates_phone(
    pg_session_factory: sessionmaker[Session],
) -> None:
    from paysplit.common.security import create_access_token
    from paysplit.modules.users.models import UserProfile

    client, app = _make_client(pg_session_factory)
    with pg_session_factory() as session:
        user = User(
            email="ngozi.phone@example.com",
            password_hash=hash_password("StrongPassword1"),
            first_name="Ngozi",
            last_name="Eze",
            role="user",
            status="active",
            email_verified_at=datetime.now(UTC),
        )
        session.add(user)
        session.commit()
        user_id = user.id
    token = create_access_token(
        subject=str(user_id),
        role="user",
        email_verified=True,
        secret=app.state.settings.JWT_SECRET,
    )
    headers = {"Authorization": f"Bearer {token}"}
    with client:
        no_country = client.patch("/api/v1/me", headers=headers, json={"phone": "08031234567"})
        assert no_country.status_code == 422
        country_only = client.patch("/api/v1/me", headers=headers, json={"country": "NG"})
        assert country_only.status_code == 422
        bad = client.patch(
            "/api/v1/me", headers=headers, json={"phone": "+234 12", "country": "NG"}
        )
        assert bad.status_code == 422

        ok = client.patch(
            "/api/v1/me", headers=headers, json={"phone": "0803 123 4567", "country": "ng"}
        )
        assert ok.status_code == 200
        assert ok.json()["profile"]["phone"] == "+2348031234567"

        # With a profile, country may be omitted.
        again = client.patch("/api/v1/me", headers=headers, json={"phone": "08091234567"})
        assert again.status_code == 200
        assert again.json()["profile"]["phone"] == "+2348091234567"
    with pg_session_factory() as session:
        profile = session.scalars(select(UserProfile).where(UserProfile.user_id == user_id)).one()
        assert (profile.country, profile.phone) == ("NG", "+2348091234567")
