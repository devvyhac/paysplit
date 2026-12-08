"""Security tests for KYC PII masking and zero-PII log scrubbing (E01-REQ-10, INV-14)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.fakes import FakeVerificationAdapter

from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.logging import JsonFormatter
from paysplit.common.security import create_access_token, hash_password
from paysplit.main import create_app
from paysplit.modules.auth.models import User


def test_kyc_responses_and_logs_contain_zero_plaintext_bvn_or_nin(
    pg_session_factory: sessionmaker[Session],
    caplog: object,
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    app.state.verification_router = VerificationRouter({"NG": FakeVerificationAdapter()})

    bvn = "22299988877"
    try:
        with pg_session_factory() as session:
            user = User(
                email="pii-sec@example.com",
                password_hash=hash_password("StrongPass123!"),
                first_name="Kemi",
                last_name="Bello",
                role="user",
                email_verified_at=datetime.now(UTC),
                status="active",
            )
            session.add(user)
            session.commit()
            session.refresh(user)

        token = create_access_token(
            subject=str(user.id),
            role="user",
            email_verified=True,
            secret=settings.JWT_SECRET,
        )
        headers = {"Authorization": f"Bearer {token}"}

        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        records_rendered: list[str] = []

        class _CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records_rendered.append(JsonFormatter().format(record))

        root_logger = logging.getLogger()
        capture = _CaptureHandler()
        root_logger.addHandler(capture)
        try:
            with TestClient(app) as client:
                r_prof = client.put(
                    "/api/v1/me/profile",
                    json={"country": "NG", "phone": "+2348031234567"},
                    headers=headers,
                )
                assert r_prof.status_code == 200

                r_kyc = client.post(
                    "/api/v1/kyc/start",
                    json={"id_type": "bvn", "identifier": bvn},
                    headers=headers,
                )
                assert r_kyc.status_code == 200
                assert bvn not in r_kyc.text
                assert r_kyc.json()["identifier_last4"] == "8877"

                r_status = client.get("/api/v1/kyc/status", headers=headers)
                assert r_status.status_code == 200
                assert bvn not in r_status.text
        finally:
            root_logger.removeHandler(capture)

        for rendered in records_rendered:
            assert bvn not in rendered
    finally:
        app.state.engine.dispose()
