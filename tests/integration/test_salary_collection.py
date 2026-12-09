"""Real-Postgres integration tests for collection accounts, pay-in webhooks & replay."""

from __future__ import annotations

import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.fakes import FakePaymentProvider

from paysplit.adapters.email.port import EmailMessage, EmailSendResult
from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.common.security import create_access_token, encrypt_pii, hash_password
from paysplit.core.kyc_types import KycStatus, StepStatus
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.ledger.models import LedgerAccount, LedgerTransaction
from paysplit.modules.ledger.service import verify_account
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.users.models import UserProfile
from paysplit.modules.webhooks.models import ProviderEvent
from paysplit.worker import JOB_TYPE_EXECUTE_SPLIT, JOB_TYPE_SEND_EMAIL, Job, run_once


class _StubEmailProvider:
    provider_name = "stub"

    def send(self, message: EmailMessage) -> EmailSendResult:
        return EmailSendResult(provider="stub", provider_message_id="msg-1")


def _create_user(
    session_factory: sessionmaker[Session],
    *,
    email: str,
    kyc_approved: bool = True,
) -> User:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    with session_factory() as session:
        user = User(
            email=email,
            password_hash=hash_password("StrongPass123!"),
            first_name="Ada",
            last_name="Okafor",
            role="user",
            email_verified_at=datetime.now(UTC),
            status="active",
        )
        session.add(user)
        session.flush()
        session.add(
            UserProfile(
                user_id=user.id,
                country="NG",
                phone="+2348012345678",
            )
        )
        if kyc_approved:
            session.add(
                KycVerification(
                    user_id=user.id,
                    provider="didit",
                    provider_reference=f"didit_{user.id}",
                    overall_status=KycStatus.APPROVED.value,
                    id_type="bvn",
                    identifier_encrypted=encrypt_pii("12345678901", settings.PII_ENCRYPTION_KEY),
                    identifier_last4="8901",
                    identity_status=StepStatus.PASSED.value,
                    liveness_status=StepStatus.PASSED.value,
                    tier="verified",
                )
            )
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


def test_provision_and_get_salary_account_idempotent(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    app = create_app(settings)
    fake_payment = FakePaymentProvider()
    app.state.payment_provider = fake_payment
    try:
        user = _create_user(pg_session_factory, email="verified@example.com", kyc_approved=True)
        headers = _auth_headers(user, settings.JWT_SECRET)

        with TestClient(app) as client:
            missing_resp = client.get("/api/v1/salary-account", headers=headers)
            assert missing_resp.status_code == 404
            assert missing_resp.json()["error"]["code"] == "COLLECTION_ACCOUNT_NOT_FOUND"

            first_resp = client.post("/api/v1/salary-account", headers=headers)
            assert first_resp.status_code == 201
            body1 = first_resp.json()
            assert body1["status"] == "active"
            assert body1["provider"] == "paystack"
            assert len(body1["account_number"]) == 10
            assert body1["bank_name"] == "Wema Bank"
            assert body1["currency"] == "NGN"

            second_resp = client.post("/api/v1/salary-account", headers=headers)
            assert second_resp.status_code == 200
            assert second_resp.json()["id"] == body1["id"]
            assert second_resp.json()["account_number"] == body1["account_number"]

            get_resp = client.get("/api/v1/salary-account", headers=headers)
            assert get_resp.status_code == 200
            assert get_resp.json()["account_number"] == body1["account_number"]
            assert get_resp.json()["ledger_account_id"] == body1["ledger_account_id"]

        assert fake_payment.calls == ["create_virtual_account"]
        with pg_session_factory() as session:
            acct_count = session.scalar(select(func.count()).select_from(CollectionAccount))
            assert acct_count == 1
            ledger_acct = session.get(LedgerAccount, body1["ledger_account_id"])
            assert ledger_acct is not None
            assert ledger_acct.account_type == "salary"
    finally:
        app.state.engine.dispose()


def test_provision_rejected_for_unverified_kyc(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    app = create_app(settings)
    fake_payment = FakePaymentProvider()
    app.state.payment_provider = fake_payment
    try:
        user = _create_user(pg_session_factory, email="nokyc@example.com", kyc_approved=False)
        headers = _auth_headers(user, settings.JWT_SECRET)

        with TestClient(app) as client:
            resp = client.post("/api/v1/salary-account", headers=headers)
        assert resp.status_code == 403
        err = resp.json()["error"]
        assert err["code"] == "KYC_REQUIRED"
        assert err["details"]["next_step"] == "start_kyc"
        assert fake_payment.calls == []
    finally:
        app.state.engine.dispose()


def test_provision_failure_saves_failed_and_retries_cleanly(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    app = create_app(settings)
    fake_payment = FakePaymentProvider(fail_on_create=True)
    app.state.payment_provider = fake_payment
    try:
        user = _create_user(pg_session_factory, email="retry@example.com", kyc_approved=True)
        headers = _auth_headers(user, settings.JWT_SECRET)

        with TestClient(app) as client:
            fail_resp = client.post("/api/v1/salary-account", headers=headers)
            assert fail_resp.status_code == 502
            assert fail_resp.json()["error"]["code"] == "PAYMENT_PROVIDER_ERROR"

            with pg_session_factory() as session:
                acct = session.scalars(
                    select(CollectionAccount).where(CollectionAccount.user_id == user.id)
                ).first()
                assert acct is not None
                assert acct.status == "failed"
                assert acct.last_error is not None

            fake_payment.fail_on_create = False
            retry_resp = client.post("/api/v1/salary-account", headers=headers)
            assert retry_resp.status_code == 201
            assert retry_resp.json()["status"] == "active"
            assert retry_resp.json()["last_error"] is None
    finally:
        app.state.engine.dispose()


def test_payment_webhook_signature_dedupe_known_and_unknown_pay_in(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    app = create_app(settings)
    fake_payment = FakePaymentProvider()
    app.state.payment_provider = fake_payment
    try:
        user = _create_user(pg_session_factory, email="payin@example.com", kyc_approved=True)
        headers = _auth_headers(user, settings.JWT_SECRET)

        with TestClient(app) as client:
            prov_resp = client.post("/api/v1/salary-account", headers=headers)
            assert prov_resp.status_code == 201
            account_number = prov_resp.json()["account_number"]
            ledger_account_id = prov_resp.json()["ledger_account_id"]

            # 1. Invalid signature -> 401 before JSON parsing or ProviderEvent write
            bad_sig_resp = client.post(
                "/api/v1/webhooks/payments",
                content=b'{"event":"charge.success"}',
                headers={"x-paystack-signature": "invalid-sig"},
            )
            assert bad_sig_resp.status_code == 401
            assert bad_sig_resp.json()["error"]["code"] == "INVALID_WEBHOOK_SIGNATURE"

            # 2. Valid simulated pay-in -> credited + ledger + execute_split job
            sim = fake_payment.simulate_pay_in(
                account_number=account_number,
                amount_kobo=600_000_00,
                currency="NGN",
                reference="ref_salary_001",
            )
            ok_resp = client.post(
                "/api/v1/webhooks/payments",
                content=sim.raw_body,
                headers=sim.headers,
            )
            assert ok_resp.status_code == 200, ok_resp.text
            assert ok_resp.json() == {"status": "ok", "duplicate": False, "outcome": "credited"}

            # 3. Duplicate event_key -> 200 duplicate: true, 0 balance change
            dup_resp = client.post(
                "/api/v1/webhooks/payments",
                content=sim.raw_body,
                headers=sim.headers,
            )
            assert dup_resp.status_code == 200
            assert dup_resp.json() == {"status": "ok", "duplicate": True}

            # 4. Unknown account_number -> unmatched SalaryPayment + AuditLog
            unknown_sim = fake_payment.simulate_pay_in(
                account_number="9999999999",
                amount_kobo=150_000_00,
                currency="NGN",
                reference="ref_unknown_001",
            )
            unknown_resp = client.post(
                "/api/v1/webhooks/payments",
                content=unknown_sim.raw_body,
                headers=unknown_sim.headers,
            )
            assert unknown_resp.status_code == 200
            assert unknown_resp.json() == {
                "status": "ok",
                "duplicate": False,
                "outcome": "unmatched",
            }

        # The worker consumes the queued execute_split job and leaves a payment
        # without active rules unexecuted for explicit Run Now or the sweep.
        # The replayed and unmatched webhooks add no salary email.
        processed = run_once(pg_session_factory, _StubEmailProvider())
        assert processed == 2

        with pg_session_factory() as session:
            email_job = session.scalars(
                select(Job).where(Job.job_type == JOB_TYPE_SEND_EMAIL)
            ).one()
            assert email_job.payload["template"] == "salary_received"
            assert email_job.payload["to"] == user.email
            assert email_job.status == "completed"

            verification = verify_account(session, ledger_account_id)
            assert verification.is_balanced is True
            assert verification.cached_balance == 600_000_00
            assert verification.computed_balance == 600_000_00

            credited = session.scalars(
                select(SalaryPayment).where(
                    SalaryPayment.provider_reference == "paystack:sim_ref_salary_001"
                )
            ).first()
            assert credited is not None
            assert credited.status == "credited"
            assert credited.user_id == user.id

            unmatched = session.scalars(
                select(SalaryPayment).where(
                    SalaryPayment.provider_reference == "paystack:sim_ref_unknown_001"
                )
            ).first()
            assert unmatched is not None
            assert unmatched.status == "unmatched"
            assert unmatched.user_id is None

            split_job = session.scalars(
                select(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT)
            ).first()
            assert split_job is not None
            assert split_job.status == "completed"
            assert split_job.idempotency_key == f"split:{credited.id}"

            unmatched_audit = session.scalars(
                select(AuditLog).where(AuditLog.action == "salary.pay_in_unmatched")
            ).first()
            assert unmatched_audit is not None

            ev_count = session.scalar(select(func.count()).select_from(ProviderEvent))
            assert ev_count == 2
    finally:
        app.state.engine.dispose()


def test_concurrent_five_thread_webhook_replay_single_credit(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    app = create_app(settings)
    fake_payment = FakePaymentProvider()
    app.state.payment_provider = fake_payment
    try:
        user = _create_user(pg_session_factory, email="concurrent@example.com", kyc_approved=True)
        headers = _auth_headers(user, settings.JWT_SECRET)

        with TestClient(app) as client:
            prov_resp = client.post("/api/v1/salary-account", headers=headers)
            assert prov_resp.status_code == 201
            account_number = prov_resp.json()["account_number"]
            ledger_account_id = prov_resp.json()["ledger_account_id"]

            sim = fake_payment.simulate_pay_in(
                account_number=account_number,
                amount_kobo=450_000_00,
                currency="NGN",
                reference="ref_concurrent_5x",
            )

            def send_one(_idx: int) -> tuple[int, dict[str, object]]:
                resp = client.post(
                    "/api/v1/webhooks/payments",
                    content=sim.raw_body,
                    headers=sim.headers,
                )
                return resp.status_code, resp.json()

            with ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(send_one, range(5)))

        assert all(status == 200 for status, _ in results)
        non_dup = [body for _, body in results if body.get("duplicate") is False]
        dups = [body for _, body in results if body.get("duplicate") is True]
        assert len(non_dup) == 1
        assert len(dups) == 4

        with pg_session_factory() as session:
            payment_count = session.scalar(select(func.count()).select_from(SalaryPayment))
            tx_count = session.scalar(select(func.count()).select_from(LedgerTransaction))
            job_count = session.scalar(
                select(func.count()).select_from(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT)
            )
            assert payment_count == 1
            assert tx_count == 1
            assert job_count == 1

            verification = verify_account(session, ledger_account_id)
            assert verification.is_balanced is True
            assert verification.cached_balance == 450_000_00
            assert verification.computed_balance == 450_000_00
    finally:
        app.state.engine.dispose()


def test_paystack_verified_transfers_credit_same_account_once_per_transaction(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack", PAYOUT_FUNDING_MODE="verified_funds")
    app = create_app(settings)
    user = _create_user(pg_session_factory, email="paystack@example.com")
    headers = _auth_headers(user, settings.JWT_SECRET)
    provision_count = 0
    secret = "sk_test_fixture"

    def transport(request: httpx.Request) -> httpx.Response:
        nonlocal provision_count
        path = request.url.path
        if path == "/customer":
            data = {"customer_code": "CUS_example", "id": 7}
        elif path == "/dedicated_account" and request.method == "GET":
            data = []
        elif path == "/dedicated_account":
            provision_count += 1
            data = {
                "account_number": "0123456789",
                "account_name": "TEST-MANAGED-ACCOUNT",
                "bank": {"name": "Test Bank", "slug": "test-bank"},
                "id": 10363575,
                "active": True,
                "currency": "NGN",
            }
        else:
            reference = path.rsplit("/", 1)[-1]
            data = {
                "id": int(reference.removeprefix("ref_")),
                "reference": reference,
                "status": "success",
                "channel": "dedicated_nuban",
                "currency": "NGN",
                "amount": 10257,
                "authorization": {"receiver_bank_account_number": "0123456789"},
            }
        return httpx.Response(200, json={"status": True, "data": data})

    with httpx.Client(transport=httpx.MockTransport(transport)) as upstream:
        app.state.payment_provider = PaystackPaymentAdapter(secret_key=secret, client=upstream)
        with TestClient(app) as client:
            first = client.post("/api/v1/salary-account", headers=headers)
            assert first.status_code == 201
            details = first.json()
            assert details["provider"] == "paystack"
            assert details["bank_name"] == "Test Bank"
            repeated = client.post("/api/v1/salary-account", headers=headers)
            assert repeated.status_code == 200
            assert repeated.json() == details
            assert provision_count == 1

            for transaction_id in [1001, 1001, 1002]:
                body = json.dumps(
                    {
                        "event": "charge.success",
                        "data": {
                            "id": transaction_id,
                            "reference": f"ref_{transaction_id}",
                            "status": "success",
                            "channel": "dedicated_nuban",
                            "currency": "NGN",
                            "amount": 10257,
                        },
                    }
                ).encode()
                signature = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
                response = client.post(
                    "/api/v1/webhooks/payments",
                    headers={"x-paystack-signature": signature, "content-type": "application/json"},
                    content=body,
                )
                assert response.status_code == 200, response.text
            assert response.json()["outcome"] == "credited"

    with pg_session_factory() as session:
        payments = session.scalars(select(SalaryPayment)).all()
        assert len(payments) == 2
        assert all(p.collection_account_id.hex == details["id"].replace("-", "") for p in payments)
        assert all(p.account_number == "0123456789" and p.amount_kobo == 10257 for p in payments)
        ledger = session.scalar(select(LedgerAccount).where(LedgerAccount.user_id == user.id))
        assert verify_account(session, account_id=ledger.id).computed_balance == 20514


def test_paystack_timeout_stays_pending_without_second_assignment(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    app = create_app(settings)
    user = _create_user(pg_session_factory, email="paystack-timeout@example.com")
    headers = _auth_headers(user, settings.JWT_SECRET)
    calls = 0

    def timeout(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path == "/customer":
            return httpx.Response(
                200, json={"status": True, "data": {"customer_code": "C", "id": 1}}
            )
        if request.method == "GET":
            return httpx.Response(200, json={"status": True, "data": []})
        calls += 1
        raise httpx.ReadTimeout("Provider did not reply", request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout)) as upstream:
        app.state.payment_provider = PaystackPaymentAdapter(
            secret_key="sk_test_fixture",
            client=upstream,
        )
        with TestClient(app) as client:
            for _ in range(2):
                response = client.post("/api/v1/salary-account", headers=headers)
                assert response.status_code == 409
                assert response.json()["error"]["code"] == "PROVISIONING_OUTCOME_UNKNOWN"

            account = client.get("/api/v1/salary-account", headers=headers).json()
            assert account["status"] == "pending"
            assert account["account_number"] is None
            assert account["last_error"]
            assert calls == 1


def test_duplicate_paystack_account_number_preserves_owner_and_blocks_retry(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings(PAYMENT_PROVIDER="paystack")
    app = create_app(settings)
    original_user = _create_user(pg_session_factory, email="original-owner@example.com")
    second_user = _create_user(pg_session_factory, email="duplicate-recipient@example.com")
    original_headers = _auth_headers(original_user, settings.JWT_SECRET)
    second_headers = _auth_headers(second_user, settings.JWT_SECRET)
    calls = 0

    def transport(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        path = request.url.path
        if path == "/customer":
            data = {"customer_code": f"CUS_{calls}", "id": calls + 1}
        elif request.method == "GET":
            data = []
        else:
            calls += 1
            data = {
                "account_number": "0123456789",
                "account_name": "Ada Okafor",
                "bank": {"name": "Test Bank"},
                "id": 1000 + calls,
                "active": True,
            }
        return httpx.Response(200, json={"status": True, "data": data})

    with httpx.Client(transport=httpx.MockTransport(transport)) as upstream:
        app.state.payment_provider = PaystackPaymentAdapter(
            secret_key="sk_test_fixture",
            client=upstream,
        )
        with TestClient(app) as client:
            original = client.post("/api/v1/salary-account", headers=original_headers)
            assert original.status_code == 201
            for _ in range(2):
                conflict = client.post("/api/v1/salary-account", headers=second_headers)
                assert conflict.status_code == 409
                error = conflict.json()["error"]
                assert error["code"] == "PROVISIONING_OUTCOME_UNKNOWN"
                assert "already assigned" in error["message"]
                assert "0123456789" not in conflict.text
            assert calls == 2
            pending = client.get("/api/v1/salary-account", headers=second_headers).json()
            assert pending["status"] == "pending"
            assert pending["account_number"] is None
            assert "already assigned" in pending["last_error"]
            assert (
                client.get("/api/v1/salary-account", headers=original_headers).json()
                == original.json()
            )

    with pg_session_factory() as session:
        second = session.scalar(
            select(CollectionAccount).where(CollectionAccount.user_id == second_user.id)
        )
        assert second is not None
        assert second.provider_account_id == "1002"
