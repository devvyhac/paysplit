"""Real-Postgres integration tests for profile setup, KYC, webhooks, and eligibility gating."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.fakes import FakeVerificationAdapter

from paysplit.adapters.email.port import EmailMessage, EmailSendResult
from paysplit.adapters.verification.port import VerificationWebhookEvent
from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.errors import BadRequestError, ForbiddenError
from paysplit.common.security import create_access_token, decrypt_pii, hash_password
from paysplit.core.kyc_types import KycStatus, RestrictedActionKind
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.kyc.models import KycEvent, KycVerification
from paysplit.modules.kyc.service import apply_webhook_event, assert_can_disburse
from paysplit.modules.ledger.models import LedgerEntry
from paysplit.modules.users import service as users_service
from paysplit.modules.webhooks.models import ProviderEvent
from paysplit.worker import JOB_TYPE_KYC_NOTIFICATION, EmailLog, Job, run_once


class _StubEmailProvider:
    provider_name = "stub"

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> EmailSendResult:
        self.sent.append(message)
        return EmailSendResult(provider="stub", provider_message_id="msg-kyc-1")


def _create_user(
    session_factory: sessionmaker[Session],
    *,
    email: str,
    verified: bool = True,
    status: str = "active",
) -> User:
    with session_factory() as session:
        user = User(
            email=email,
            password_hash=hash_password("StrongPass123!"),
            first_name="Ada",
            last_name="Okafor",
            role="user",
            email_verified_at=datetime.now(UTC) if verified else None,
            status=status,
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


def _sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def test_profile_setup_and_validation_against_postgres(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    try:
        unverified = _create_user(
            pg_session_factory,
            email="unverified@example.com",
            verified=False,
        )
        verified = _create_user(pg_session_factory, email="verified@example.com", verified=True)

        with TestClient(app) as client:
            # Unverified user gets 403 on PUT /api/v1/me/profile
            r_unverified = client.put(
                "/api/v1/me/profile",
                json={"country": "NG", "phone": "08031234567"},
                headers=_auth_headers(unverified, settings.JWT_SECRET),
            )
            assert r_unverified.status_code == 403

            # Invalid phone returns 422 VALIDATION_ERROR
            r_invalid = client.put(
                "/api/v1/me/profile",
                json={"country": "NG", "phone": "not-a-phone"},
                headers=_auth_headers(verified, settings.JWT_SECRET),
            )
            assert r_invalid.status_code == 422
            assert r_invalid.json()["error"]["code"] == "VALIDATION_ERROR"

            # Valid Nigerian local phone normalizes to E.164
            r_ok = client.put(
                "/api/v1/me/profile",
                json={"country": "NG", "phone": "08031234567", "expected_salary_day": 25},
                headers=_auth_headers(verified, settings.JWT_SECRET),
            )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["country"] == "NG"
            assert body["phone"] == "+2348031234567"
            assert body["expected_salary_day"] == 25

            # GET /api/v1/me and PATCH /api/v1/me
            r_me = client.get("/api/v1/me", headers=_auth_headers(verified, settings.JWT_SECRET))
            assert r_me.status_code == 200
            assert r_me.json()["profile"]["phone"] == "+2348031234567"

            r_patch = client.patch(
                "/api/v1/me",
                json={"first_name": "Chidinma"},
                headers=_auth_headers(verified, settings.JWT_SECRET),
            )
            assert r_patch.status_code == 200
            assert r_patch.json()["first_name"] == "Chidinma"
    finally:
        app.state.engine.dispose()


def test_full_kyc_challenge_liveness_webhook_and_resumption_flow(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    fake_adapter = FakeVerificationAdapter(
        webhook_secret=settings.DIDIT_WEBHOOK_SECRET,
        require_code=True,
        valid_code="654321",
    )
    app.state.verification_router = VerificationRouter({"NG": fake_adapter})

    try:
        user = _create_user(pg_session_factory, email="kycuser@example.com", verified=True)
        headers = _auth_headers(user, settings.JWT_SECRET)
        bvn = "22233344455"

        with TestClient(app) as client:
            # 1. Initial GET /kyc/status returns not_started + start_kyc
            r_init = client.get("/api/v1/kyc/status", headers=headers)
            assert r_init.status_code == 200
            assert r_init.json()["overall_status"] == "not_started"
            assert r_init.json()["next_action"] == "start_kyc"

            # 1b. Starting KYC without a profile -> 422 PROFILE_REQUIRED
            r_no_prof = client.post(
                "/api/v1/kyc/start",
                json={"id_type": "bvn", "identifier": bvn},
                headers=headers,
            )
            assert r_no_prof.status_code == 422
            assert r_no_prof.json()["error"]["code"] == "PROFILE_REQUIRED"

            # 2. Profile setup
            r_prof = client.put(
                "/api/v1/me/profile",
                json={"country": "NG", "phone": "+2348031234567"},
                headers=headers,
            )
            assert r_prof.status_code == 200

            # 3. Start KYC -> requires OTP code (action_required)
            r_start = client.post(
                "/api/v1/kyc/start",
                json={"id_type": "bvn", "identifier": bvn},
                headers=headers,
            )
            assert r_start.status_code == 200
            start_data = r_start.json()
            assert start_data["overall_status"] == "action_required"
            assert start_data["next_action"] == "submit_code"
            assert start_data["identifier_last4"] == "4455"
            assert bvn not in json.dumps(start_data)

            # 4. Liveness before identity passes -> 409
            r_early_live = client.post(
                "/api/v1/kyc/liveness",
                json={"selfie_image": "data:image/jpeg;base64,AAAAAAAAAAAA"},
                headers=headers,
            )
            assert r_early_live.status_code == 409

            # 5. Wrong challenge code -> 400 KYC_CHALLENGE_FAILED, status unchanged
            r_bad_code = client.post(
                "/api/v1/kyc/submit-code",
                json={"code": "000000"},
                headers=headers,
            )
            assert r_bad_code.status_code == 400
            assert r_bad_code.json()["error"]["code"] == "KYC_CHALLENGE_FAILED"
            assert client.get("/api/v1/kyc/status", headers=headers).json()["overall_status"] == (
                "action_required"
            )

            # 6. Valid challenge code -> identity passes, next_action = submit_liveness
            r_good_code = client.post(
                "/api/v1/kyc/submit-code",
                json={"code": "654321"},
                headers=headers,
            )
            assert r_good_code.status_code == 200
            assert r_good_code.json()["identity_status"] == "passed"
            assert r_good_code.json()["next_action"] == "submit_liveness"

            # 7. Liveness submission -> pending_review (not approved until webhook)
            r_live = client.post(
                "/api/v1/kyc/liveness",
                json={"selfie_image": "data:image/jpeg;base64,AAAAAAAAAAAA"},
                headers=headers,
            )
            assert r_live.status_code == 200
            assert r_live.json()["overall_status"] == "pending_review"
            assert r_live.json()["next_action"] == "await_verification"

            with pg_session_factory() as session:
                ver = session.scalars(
                    select(KycVerification).where(KycVerification.user_id == user.id)
                ).one()
                assert ver.identifier_encrypted != bvn
                assert decrypt_pii(ver.identifier_encrypted, settings.PII_ENCRYPTION_KEY) == bvn
                provider_ref = ver.provider_reference
                assert provider_ref is not None

            # 8. Webhook with invalid HMAC -> 401
            wh_payload = json.dumps(
                {
                    "event_id": "evt_didit_001",
                    "event": "kyc.approved",
                    "reference_id": provider_ref,
                    "status": "approved",
                }
            ).encode("utf-8")
            r_bad_wh = client.post(
                "/api/v1/webhooks/kyc",
                content=wh_payload,
                headers={"Content-Type": "application/json", "X-Signature-V2": "invalid"},
            )
            assert r_bad_wh.status_code == 401

            # 9. Webhook with valid HMAC -> 200, sets approved + tier=verified + job + audit
            sig = _sign(wh_payload, settings.DIDIT_WEBHOOK_SECRET)
            r_good_wh = client.post(
                "/api/v1/webhooks/kyc",
                content=wh_payload,
                headers={"Content-Type": "application/json", "X-Signature-V2": sig},
            )
            assert r_good_wh.status_code == 200
            assert r_good_wh.json() == {"status": "ok", "duplicate": False}

            # 10. Duplicate webhook -> 200 no-op
            r_dup_wh = client.post(
                "/api/v1/webhooks/kyc",
                content=wh_payload,
                headers={"Content-Type": "application/json", "X-Signature-V2": sig},
            )
            assert r_dup_wh.status_code == 200
            assert r_dup_wh.json() == {"status": "ok", "duplicate": True}

            # 11. GET /kyc/status now approved + complete
            r_final = client.get("/api/v1/kyc/status", headers=headers)
            assert r_final.status_code == 200
            assert r_final.json()["overall_status"] == "approved"
            assert r_final.json()["tier"] == "verified"
            assert r_final.json()["next_action"] == "complete"

            # 12. Re-starting KYC when already approved -> 409
            r_restart = client.post(
                "/api/v1/kyc/start",
                json={"id_type": "nin", "identifier": "12345678901"},
                headers=headers,
            )
            assert r_restart.status_code == 409

            with pg_session_factory() as session:
                events = session.scalars(select(KycEvent)).all()
                assert len(events) >= 4
                pe = session.scalars(select(ProviderEvent)).all()
                assert len(pe) == 1
                jobs = session.scalars(
                    select(Job).where(Job.job_type == JOB_TYPE_KYC_NOTIFICATION)
                ).all()
                assert len(jobs) == 1
                audits = session.scalars(
                    select(AuditLog).where(AuditLog.action == "kyc.status_updated")
                ).all()
                assert len(audits) == 1

            # 13. Drain worker outbox for kyc_notification job
            stub_email = _StubEmailProvider()
            processed = run_once(pg_session_factory, stub_email)
            assert processed == 1
            assert len(stub_email.sent) == 1
            assert "approved" in stub_email.sent[0].text
            with pg_session_factory() as session:
                job_row = session.scalars(
                    select(Job).where(Job.job_type == JOB_TYPE_KYC_NOTIFICATION)
                ).one()
                assert job_row.status == "completed"
                email_log = session.scalars(
                    select(EmailLog).where(EmailLog.template == "kyc_notification")
                ).one()
                assert email_log.status == "sent"
    finally:
        app.state.engine.dispose()


def test_assert_can_disburse_gates_all_restricted_actions_and_tier_limits(
    pg_session_factory: sessionmaker[Session],
) -> None:
    unverified = _create_user(pg_session_factory, email="gate-unverified@example.com")
    verified = _create_user(pg_session_factory, email="gate-verified@example.com")
    suspended = _create_user(
        pg_session_factory,
        email="gate-suspended@example.com",
        status="suspended",
    )

    with pg_session_factory() as session:
        session.add(
            KycVerification(
                id=uuid.uuid4(),
                user_id=verified.id,
                provider="didit",
                provider_reference="ref_gate_verified",
                overall_status="approved",
                id_type="bvn",
                identifier_encrypted="enc",
                identifier_last4="4455",
                identity_status="passed",
                liveness_status="passed",
                tier="verified",
            )
        )
        session.commit()

        for action in RestrictedActionKind:
            # Unverified user blocked with KYC_REQUIRED
            with pytest.raises(ForbiddenError) as exc_unv:
                assert_can_disburse(session, unverified, 100_000, action)
            assert exc_unv.value.code == "KYC_REQUIRED"
            assert exc_unv.value.details["next_step"] == "start_kyc"

            # Suspended user blocked with ACCOUNT_INACTIVE
            with pytest.raises(ForbiddenError) as exc_susp:
                assert_can_disburse(session, suspended, 100_000, action)
            assert exc_susp.value.code == "ACCOUNT_INACTIVE"

            # Verified user above 50_000_000 kobo blocked with TIER_LIMIT_EXCEEDED
            with pytest.raises(ForbiddenError) as exc_lim:
                assert_can_disburse(session, verified, 50_000_001, action)
            assert exc_lim.value.code == "TIER_LIMIT_EXCEEDED"

            # Daily cap (200_000_000 kobo) exceeded
            with pytest.raises(ForbiddenError) as exc_daily:
                assert_can_disburse(
                    session,
                    verified,
                    10_000_000,
                    action,
                    daily_spent_kobo=195_000_000,
                )
            assert exc_daily.value.code == "TIER_LIMIT_EXCEEDED"

            # Monthly cap (1_000_000_000 kobo) exceeded
            with pytest.raises(ForbiddenError) as exc_monthly:
                assert_can_disburse(
                    session,
                    verified,
                    10_000_000,
                    action,
                    monthly_spent_kobo=995_000_000,
                )
            assert exc_monthly.value.code == "TIER_LIMIT_EXCEEDED"

            # Verified user within tier cap passes
            assert_can_disburse(session, verified, 50_000_000, action)

            # Non-positive amount rejected with BadRequestError
            with pytest.raises(BadRequestError) as exc_bad_amt:
                assert_can_disburse(session, verified, 0, action)
            assert exc_bad_amt.value.code == "INVALID_AMOUNT"


def test_webhook_guards_against_regression_and_unverified_identity_promotion(
    pg_session_factory: sessionmaker[Session],
) -> None:
    u_approved = _create_user(pg_session_factory, email="wh-approved@example.com")
    u_pending_id = _create_user(pg_session_factory, email="wh-pending-id@example.com")

    with pg_session_factory() as session:
        v_approved = KycVerification(
            id=uuid.uuid4(),
            user_id=u_approved.id,
            provider="didit",
            provider_reference="ref_wh_approved",
            overall_status="approved",
            id_type="bvn",
            identifier_encrypted="enc",
            identifier_last4="4455",
            identity_status="passed",
            liveness_status="passed",
            tier="verified",
        )
        v_pending_id = KycVerification(
            id=uuid.uuid4(),
            user_id=u_pending_id.id,
            provider="didit",
            provider_reference="ref_wh_pending_id",
            overall_status="action_required",
            id_type="bvn",
            identifier_encrypted="enc",
            identifier_last4="4455",
            identity_status="action_required",
            liveness_status="not_started",
            tier="unverified",
        )
        session.add_all([v_approved, v_pending_id])
        session.commit()

        # Late rejected webhook must not regress approved verification
        res_approved = apply_webhook_event(
            session,
            event=VerificationWebhookEvent(
                provider="didit",
                event_key="evt_late_reject",
                event_type="kyc.rejected",
                provider_reference="ref_wh_approved",
                liveness_status="failed",
                overall_status=KycStatus.REJECTED,
                raw_status="rejected",
            ),
        )
        assert res_approved is not None
        assert res_approved.overall_status == "approved"
        assert res_approved.liveness_status == "passed"

        # Approved webhook must not promote action_required identity_status to passed
        res_pending = apply_webhook_event(
            session,
            event=VerificationWebhookEvent(
                provider="didit",
                event_key="evt_premature_approve",
                event_type="kyc.approved",
                provider_reference="ref_wh_pending_id",
                identity_status="passed",
                liveness_status="passed",
                overall_status=KycStatus.APPROVED,
                raw_status="approved",
            ),
        )
        assert res_pending is not None
        assert res_pending.identity_status == "action_required"
        assert res_pending.overall_status != "approved"
        assert res_pending.tier == "unverified"

        # Approved webhook promotes pending identity_status to passed & approves
        v_pending_id.identity_status = "pending"
        v_pending_id.overall_status = "in_progress"
        session.commit()
        res_async_ok = apply_webhook_event(
            session,
            event=VerificationWebhookEvent(
                provider="didit",
                event_key="evt_async_approve",
                event_type="kyc.approved",
                provider_reference="ref_wh_pending_id",
                identity_status="passed",
                liveness_status="passed",
                overall_status=KycStatus.APPROVED,
                raw_status="approved",
            ),
        )
        assert res_async_ok is not None
        assert res_async_ok.overall_status == "approved"
        assert res_async_ok.tier == "verified"

        # Reverification required downgrades approved -> reverification_required & resets steps
        res_reverify = apply_webhook_event(
            session,
            event=VerificationWebhookEvent(
                provider="didit",
                event_key="evt_reverify",
                event_type="kyc.reverification_required",
                provider_reference="ref_wh_approved",
                overall_status=KycStatus.REVERIFICATION_REQUIRED,
                raw_status="reverification_required",
                failure_reason="Document expired",
            ),
        )
        assert res_reverify is not None
        assert res_reverify.overall_status == "reverification_required"
        assert res_reverify.tier == "unverified"
        assert res_reverify.identity_status == "not_started"
        assert res_reverify.liveness_status == "not_started"


def test_start_kyc_unsupported_country_returns_422(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    app.state.verification_router = VerificationRouter({"NG": FakeVerificationAdapter()})
    try:
        user = _create_user(pg_session_factory, email="uk-user@example.com")
        headers = _auth_headers(user, settings.JWT_SECRET)
        with TestClient(app) as client:
            r_prof = client.put(
                "/api/v1/me/profile",
                json={"country": "US", "phone": "+14155552671"},
                headers=headers,
            )
            assert r_prof.status_code == 200

            r_kyc = client.post(
                "/api/v1/kyc/start",
                json={"id_type": "bvn", "identifier": "22233344455"},
                headers=headers,
            )
            assert r_kyc.status_code == 422
            assert r_kyc.json()["error"]["code"] == "UNSUPPORTED_COUNTRY"
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize(
    ("utc_now", "day", "expected"),
    [
        (datetime(2025, 2, 27, 23, 30, tzinfo=UTC), 31, "2025-02-28"),
        (datetime(2024, 2, 27, 12, tzinfo=UTC), 31, "2024-02-29"),
        (datetime(2025, 2, 28, 23, 30, tzinfo=UTC), 31, "2025-03-31"),
        (datetime(2025, 12, 31, 12, tzinfo=UTC), 30, "2026-01-30"),
    ],
)
def test_expected_salary_day_uses_lagos_calendar(
    pg_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    utc_now: datetime,
    day: int,
    expected: str,
) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo) -> datetime:
            assert tz.key == "Africa/Lagos"
            return utc_now.astimezone(tz)

    monkeypatch.setattr(users_service, "datetime", Clock)
    settings = make_test_settings()
    app = create_app(settings)
    user = _create_user(pg_session_factory, email="salary-day@example.com")
    headers = _auth_headers(user, settings.JWT_SECRET)
    url = "/api/v1/me/expected-salary-day"

    try:
        with TestClient(app) as client:
            missing_profile = client.put(url, headers=headers, json={"expected_salary_day": day})
            assert missing_profile.status_code == 422
            assert missing_profile.json()["error"]["code"] == "PROFILE_REQUIRED"
            profile = client.put(
                "/api/v1/me/profile",
                headers=headers,
                json={"country": "NG", "phone": "08031234567"},
            )
            assert profile.status_code == 200

            saved = client.put(url, headers=headers, json={"expected_salary_day": day})
            assert saved.status_code == 200, saved.text
            assert saved.json() == {
                "expected_salary_day": day,
                "next_expected_salary_date": expected,
            }
            me = client.get("/api/v1/me", headers=headers).json()
            assert me["profile"]["expected_salary_day"] == day
            assert me["profile"]["phone"] == "+2348031234567"

            for invalid in (0, 32, 1.5, True, "31", None):
                rejected = client.put(url, headers=headers, json={"expected_salary_day": invalid})
                assert rejected.status_code == 422
                assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"

            unverified = _create_user(
                pg_session_factory,
                email="unverified-salary-day@example.com",
                verified=False,
            )
            forbidden = client.put(
                url,
                headers=_auth_headers(unverified, settings.JWT_SECRET),
                json={"expected_salary_day": day},
            )
            assert forbidden.status_code == 403
            assert forbidden.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    finally:
        app.state.engine.dispose()

    with pg_session_factory() as session:
        profile_audits = session.scalars(
            select(AuditLog).where(
                AuditLog.actor_user_id == user.id,
                AuditLog.action == "user.profile_updated",
            )
        ).all()
        assert len(profile_audits) == 2
        audit_metadata = [audit.metadata_json for audit in profile_audits]
        assert {"fields": ["expected_salary_day"]} in audit_metadata
        assert session.scalar(select(Job.id)) is None
        assert session.scalar(select(LedgerEntry.id)) is None
