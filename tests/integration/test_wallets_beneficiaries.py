"""Integration tests for Wallets CRUD, Banks, Beneficiaries CRUD, and OpenAPI (E03-REQ-01..03)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.fakes import FakePaymentProvider

from paysplit.common.security import create_access_token, decrypt_pii, hash_password
from paysplit.core.ledger_rules import AccountType, PostingEntry
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.ledger.service import get_or_create_system_account, post_transaction
from paysplit.modules.wallets.models import Wallet
from paysplit.worker import JOB_TYPE_EXECUTE_SPLIT, Job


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
            first_name="Ada",
            last_name="Okafor",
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


def test_wallets_crud_pagination_and_archive_guards(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    try:
        user = _create_user(pg_session_factory, email="wallet-owner@example.com")
        headers = _auth_headers(user, settings.JWT_SECRET)

        with TestClient(app) as client:
            bad_create = client.post(
                "/api/v1/wallets",
                json={"name": "Zero Target", "category": "savings", "target_amount_kobo": 0},
                headers=headers,
            )
            assert bad_create.status_code == 422
            assert bad_create.json()["error"]["code"] == "VALIDATION_ERROR"

            created_ids: list[str] = []
            for idx, category in enumerate(("savings", "emergency", "rent"), start=1):
                resp = client.post(
                    "/api/v1/wallets",
                    json={
                        "name": f"Wallet {idx}",
                        "category": category,
                        "description": f"Goal {idx}",
                        "target_amount_kobo": idx * 100_000,
                    },
                    headers=headers,
                )
                assert resp.status_code == 201
                body = resp.json()
                assert body["balance_kobo"] == 0
                assert body["currency"] == "NGN"
                assert body["existing_rule"] is None
                assert body["archived_at"] is None
                created_ids.append(body["id"])

            page1 = client.get("/api/v1/wallets?limit=2", headers=headers)
            assert page1.status_code == 200
            p1_body = page1.json()
            assert len(p1_body["items"]) == 2
            assert p1_body["next_cursor"] is not None

            page2 = client.get(
                f"/api/v1/wallets?limit=2&cursor={p1_body['next_cursor']}",
                headers=headers,
            )
            assert page2.status_code == 200
            p2_body = page2.json()
            assert len(p2_body["items"]) == 1
            assert p2_body["next_cursor"] is None

            target_id = created_ids[0]
            bad_patch = client.patch(
                f"/api/v1/wallets/{target_id}",
                json={"target_amount_kobo": -50},
                headers=headers,
            )
            assert bad_patch.status_code == 422
            assert bad_patch.json()["error"]["code"] == "VALIDATION_ERROR"

            patched = client.patch(
                f"/api/v1/wallets/{target_id}",
                json={"name": "Updated Wallet 1", "target_amount_kobo": 250_000},
                headers=headers,
            )
            assert patched.status_code == 200
            assert patched.json()["name"] == "Updated Wallet 1"
            assert patched.json()["target_amount_kobo"] == 250_000

            # Fund wallet via ledger and verify WALLET_HAS_FUNDS blocks archive
            with pg_session_factory() as session:
                wallet_row = session.get(Wallet, uuid.UUID(target_id))
                assert wallet_row is not None
                sys_inflow = get_or_create_system_account(session, AccountType.EXTERNAL, "NGN")
                post_transaction(
                    session,
                    entries=[
                        PostingEntry(sys_inflow.id, -50_000, "NGN"),
                        PostingEntry(wallet_row.ledger_account_id, 50_000, "NGN"),
                    ],
                    idempotency_key=f"fund-{target_id}",
                    event_type="test_wallet_credit",
                )
                session.commit()

            funded_get = client.get(f"/api/v1/wallets/{target_id}", headers=headers)
            assert funded_get.status_code == 200
            assert funded_get.json()["balance_kobo"] == 50_000

            funded_del = client.delete(f"/api/v1/wallets/{target_id}", headers=headers)
            assert funded_del.status_code == 409
            assert funded_del.json()["error"]["code"] == "WALLET_HAS_FUNDS"

            # Empty wallet with pending execute_split job -> WALLET_HAS_PENDING_ACTIVITY
            empty_id = created_ids[1]
            with pg_session_factory() as session:
                job = Job(
                    job_type=JOB_TYPE_EXECUTE_SPLIT,
                    idempotency_key=f"exec-{uuid.uuid4()}",
                    payload={"user_id": str(user.id), "amount_kobo": 100_000},
                    status="pending",
                )
                session.add(job)
                session.commit()

            pending_del = client.delete(f"/api/v1/wallets/{empty_id}", headers=headers)
            assert pending_del.status_code == 409
            assert pending_del.json()["error"]["code"] == "WALLET_HAS_PENDING_ACTIVITY"

            # Complete pending job, then archive empty wallet succeeds
            with pg_session_factory() as session:
                pending_job = session.scalars(select(Job)).first()
                assert pending_job is not None
                pending_job.status = "completed"
                session.commit()

            archived_del = client.delete(f"/api/v1/wallets/{empty_id}", headers=headers)
            assert archived_del.status_code == 200
            assert archived_del.json()["archived_at"] is not None

            listed_after = client.get("/api/v1/wallets", headers=headers)
            assert listed_after.status_code == 200
            remaining_ids = {item["id"] for item in listed_after.json()["items"]}
            assert empty_id not in remaining_ids
            assert target_id in remaining_ids

            with pg_session_factory() as session:
                actions = list(
                    session.scalars(
                        select(AuditLog.action).where(AuditLog.actor_user_id == user.id)
                    ).all()
                )
                assert "wallet.created" in actions
                assert "wallet.updated" in actions
                assert "wallet.archived" in actions
    finally:
        app.state.engine.dispose()


def test_banks_and_beneficiaries_crud_with_resolution_and_encryption(
    pg_session_factory: sessionmaker[Session],
) -> None:
    settings = make_test_settings()
    app = create_app(settings)
    fake_payment = FakePaymentProvider()
    app.state.payment_provider = fake_payment
    try:
        user = _create_user(pg_session_factory, email="ben-owner@example.com")
        headers = _auth_headers(user, settings.JWT_SECRET)

        with TestClient(app) as client:
            banks_resp = client.get("/api/v1/banks", headers=headers)
            assert banks_resp.status_code == 200
            assert len(banks_resp.json()["banks"]) == 3

            fake_payment.fail_on_banks = True
            banks_err = client.get("/api/v1/banks", headers=headers)
            assert banks_err.status_code == 502
            assert banks_err.json()["error"]["code"] == "PAYMENT_PROVIDER_ERROR"
            fake_payment.fail_on_banks = False

            res_ok = client.post(
                "/api/v1/beneficiaries/resolve",
                json={"bank_code": "058", "account_number": "0123456789"},
                headers=headers,
            )
            assert res_ok.status_code == 200
            assert res_ok.json()["account_name"] == "VERIFIED HOLDER 6789"

            res_bad = client.post(
                "/api/v1/beneficiaries/resolve",
                json={"bank_code": "058", "account_number": "0000000000"},
                headers=headers,
            )
            assert res_bad.status_code == 400
            assert res_bad.json()["error"]["code"] == "INVALID_BANK_ACCOUNT"

            create_resp = client.post(
                "/api/v1/beneficiaries",
                json={
                    "name": "Mum",
                    "category": "family",
                    "bank_code": "058",
                    "bank_name": "Guaranty Trust Bank",
                    "account_number": "0123456789",
                    "narration": "Monthly upkeep",
                },
                headers=headers,
            )
            assert create_resp.status_code == 201
            ben = create_resp.json()
            assert ben["account_last4"] == "6789"
            assert ben["account_number_masked"] == "******6789"
            assert ben["account_name"] == "VERIFIED HOLDER 6789"
            assert ben["existing_rule"] is None
            assert "0123456789" not in create_resp.text

            with pg_session_factory() as session:
                row = session.get(Beneficiary, uuid.UUID(ben["id"]))
                assert row is not None
                assert row.account_number_encrypted != "0123456789"
                assert (
                    decrypt_pii(row.account_number_encrypted, settings.PII_ENCRYPTION_KEY)
                    == "0123456789"
                )

            # Invalid update preserves prior data
            bad_patch = client.patch(
                f"/api/v1/beneficiaries/{ben['id']}",
                json={"account_number": "0000000000"},
                headers=headers,
            )
            assert bad_patch.status_code == 400
            assert bad_patch.json()["error"]["code"] == "INVALID_BANK_ACCOUNT"

            after_bad_patch = client.get(f"/api/v1/beneficiaries/{ben['id']}", headers=headers)
            assert after_bad_patch.status_code == 200
            assert after_bad_patch.json()["account_last4"] == "6789"

            # Valid update re-resolves
            good_patch = client.patch(
                f"/api/v1/beneficiaries/{ben['id']}",
                json={
                    "bank_code": "044",
                    "bank_name": "Access Bank",
                    "account_number": "9876543210",
                },
                headers=headers,
            )
            assert good_patch.status_code == 200
            assert good_patch.json()["account_last4"] == "3210"
            assert good_patch.json()["account_name"] == "VERIFIED HOLDER 3210"

            # Soft remove
            del_resp = client.delete(f"/api/v1/beneficiaries/{ben['id']}", headers=headers)
            assert del_resp.status_code == 200
            assert del_resp.json()["removed_at"] is not None

            list_resp = client.get("/api/v1/beneficiaries", headers=headers)
            assert list_resp.status_code == 200
            assert list_resp.json()["items"] == []
    finally:
        app.state.engine.dispose()


def test_openapi_exposes_wallets_banks_beneficiaries_schemas() -> None:
    settings = make_test_settings()
    app = create_app(settings)
    try:
        schema = app.openapi()
        paths = schema["paths"]
        assert "/api/v1/wallets" in paths
        assert "/api/v1/wallets/{wallet_id}" in paths
        assert "/api/v1/banks" in paths
        assert "/api/v1/beneficiaries/resolve" in paths
        assert "/api/v1/beneficiaries" in paths
        assert "/api/v1/beneficiaries/{beneficiary_id}" in paths

        components = schema["components"]["schemas"]
        assert "WalletResponse" in components
        assert "existing_rule" in components["WalletResponse"]["properties"]
        assert "BeneficiaryResponse" in components
        assert "existing_rule" in components["BeneficiaryResponse"]["properties"]
        assert "account_number_masked" in components["BeneficiaryResponse"]["properties"]
        assert "BankListResponse" in components
        assert "ResolvedAccountResponse" in components
    finally:
        app.state.engine.dispose()
