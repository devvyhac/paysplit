"""Security tests for Wallets & Beneficiaries: auth, IDOR, PII masking, log scrubbing."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.fakes import FakePaymentProvider

from paysplit.common.logging import JsonFormatter
from paysplit.common.security import create_access_token, hash_password
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User


def _create_user(
    session_factory: sessionmaker[Session],
    *,
    email: str,
    email_verified: bool = True,
) -> User:
    with session_factory() as session:
        user = User(
            email=email,
            password_hash=hash_password("StrongPass123!"),
            first_name="Kemi",
            last_name="Bello",
            role="user",
            email_verified_at=datetime.now(UTC) if email_verified else None,
            status="active",
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        return user


def _auth_headers(user: User, secret: str) -> dict[str, str]:
    token = create_access_token(
        subject=str(user.id),
        role=user.role,
        email_verified=user.email_verified_at is not None,
        secret=secret,
    )
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_and_unverified_access_blocked(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    try:
        unverified = _create_user(
            pg_session_factory,
            email="unverified-dest@example.com",
            email_verified=False,
        )
        unverified_headers = _auth_headers(unverified, settings.JWT_SECRET)

        with TestClient(app) as client:
            assert client.get("/api/v1/wallets").status_code == 401
            assert client.get("/api/v1/banks").status_code == 401
            assert client.get("/api/v1/beneficiaries").status_code == 401

            r_wallet = client.post(
                "/api/v1/wallets",
                json={"name": "Blocked", "category": "savings"},
                headers=unverified_headers,
            )
            assert r_wallet.status_code == 403
            assert r_wallet.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

            r_ben = client.post(
                "/api/v1/beneficiaries",
                json={
                    "name": "Blocked",
                    "category": "family",
                    "bank_code": "058",
                    "bank_name": "GTBank",
                    "account_number": "0123456789",
                },
                headers=unverified_headers,
            )
            assert r_ben.status_code == 403
            assert r_ben.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    finally:
        app.state.engine.dispose()


def test_idor_isolation_and_zero_plaintext_account_number_in_logs(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    app.state.payment_provider = FakePaymentProvider()
    raw_account = "0192837465"
    try:
        owner = _create_user(pg_session_factory, email="owner-sec@example.com")
        attacker = _create_user(pg_session_factory, email="attacker-sec@example.com")
        owner_headers = _auth_headers(owner, settings.JWT_SECRET)
        attacker_headers = _auth_headers(attacker, settings.JWT_SECRET)

        records_rendered: list[str] = []

        class _CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records_rendered.append(JsonFormatter().format(record))

        root_logger = logging.getLogger()
        capture = _CaptureHandler()
        root_logger.addHandler(capture)
        try:
            with TestClient(app) as client:
                w_resp = client.post(
                    "/api/v1/wallets",
                    json={"name": "Owner Vault", "category": "savings"},
                    headers=owner_headers,
                )
                assert w_resp.status_code == 201
                wallet_id = w_resp.json()["id"]

                b_resp = client.post(
                    "/api/v1/beneficiaries",
                    json={
                        "name": "Owner Ben",
                        "category": "family",
                        "bank_code": "058",
                        "bank_name": "GTBank",
                        "account_number": raw_account,
                    },
                    headers=owner_headers,
                )
                assert b_resp.status_code == 201
                assert raw_account not in b_resp.text
                ben_id = b_resp.json()["id"]

                # Attacker cannot read, update, or delete owner's wallet or beneficiary
                for method, path in (
                    ("get", f"/api/v1/wallets/{wallet_id}"),
                    ("delete", f"/api/v1/wallets/{wallet_id}"),
                ):
                    r = getattr(client, method)(path, headers=attacker_headers)
                    assert r.status_code == 404
                    assert r.json()["error"]["code"] == "WALLET_NOT_FOUND"

                r_w_patch = client.patch(
                    f"/api/v1/wallets/{wallet_id}",
                    json={"name": "Hijacked"},
                    headers=attacker_headers,
                )
                assert r_w_patch.status_code == 404
                assert r_w_patch.json()["error"]["code"] == "WALLET_NOT_FOUND"

                for method, path in (
                    ("get", f"/api/v1/beneficiaries/{ben_id}"),
                    ("delete", f"/api/v1/beneficiaries/{ben_id}"),
                ):
                    r = getattr(client, method)(path, headers=attacker_headers)
                    assert r.status_code == 404
                    assert r.json()["error"]["code"] == "BENEFICIARY_NOT_FOUND"

                r_b_patch = client.patch(
                    f"/api/v1/beneficiaries/{ben_id}",
                    json={"name": "Hijacked"},
                    headers=attacker_headers,
                )
                assert r_b_patch.status_code == 404
                assert r_b_patch.json()["error"]["code"] == "BENEFICIARY_NOT_FOUND"

                # Owner's resources remain intact
                owner_wallet = client.get(
                    f"/api/v1/wallets/{wallet_id}",
                    headers=owner_headers,
                )
                assert owner_wallet.json()["name"] == "Owner Vault"
                owner_ben = client.get(
                    f"/api/v1/beneficiaries/{ben_id}",
                    headers=owner_headers,
                )
                assert owner_ben.json()["name"] == "Owner Ben"
        finally:
            root_logger.removeHandler(capture)

        for rendered in records_rendered:
            assert raw_account not in rendered

        with pg_session_factory() as session:
            audit_rows = session.scalars(select(AuditLog)).all()
            for row in audit_rows:
                assert raw_account not in str(row.metadata_json)
    finally:
        app.state.engine.dispose()
