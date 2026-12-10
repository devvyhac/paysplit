"""PostgreSQL proof for preview isolation and mixed-trigger idempotency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _auth_headers, _create_user, _StubEmailProvider

from paysplit.adapters.payment.port import PayInWebhookEvent
from paysplit.common.errors import ConflictError
from paysplit.main import create_app
from paysplit.modules.auth.models import User
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits import service as split_service
from paysplit.modules.splits.models import SplitExecution, SplitExecutionItem
from paysplit.modules.webhooks.service import ingest_payment_event
from paysplit.worker import JOB_TYPE_EXECUTE_SPLIT, Job, run_once


@pytest.fixture
def split_api(pg_session_factory):
    settings = make_test_settings(PAYMENT_PROVIDER="simulator")
    app = create_app(settings)
    app.state.session_factory = pg_session_factory
    user = _create_user(pg_session_factory, email="split-execution@example.test")
    headers = _auth_headers(user, settings.JWT_SECRET)
    try:
        with TestClient(app) as client:
            yield client, user, headers, settings
    finally:
        app.state.engine.dispose()


def _prepare(split_api, pg_session_factory, reference: str):
    client, user, headers, _settings = split_api
    account = client.post("/api/v1/salary-account", headers=headers)
    assert account.status_code in (200, 201), account.text
    wallet = client.post(
        "/api/v1/wallets", headers=headers, json={"name": "Emergency", "category": "emergency"}
    )
    assert wallet.status_code == 201, wallet.text
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Emergency allocation",
            "destination_type": "wallet",
            "wallet_id": wallet.json()["id"],
            "method": "fixed",
            "value": 25_000,
            "priority": 1,
        },
    )
    assert rule.status_code == 201, rule.text
    active = client.post(f"/api/v1/rules/{rule.json()['id']}/activate", headers=headers)
    assert active.status_code == 200, active.text
    with pg_session_factory() as session:
        outcome = ingest_payment_event(
            session,
            event=PayInWebhookEvent(
                provider="simulator",
                event_key=reference,
                event_type="salary.pay_in",
                provider_reference=reference,
                account_number=account.json()["account_number"],
                amount_kobo=100_000,
                currency="NGN",
                paid_at=datetime.now(UTC),
                is_confirmed_pay_in=True,
                raw_metadata={"simulated": True},
            ),
        )
        assert outcome == "credited"
        payment = session.scalar(
            select(SalaryPayment).where(SalaryPayment.provider_reference == reference)
        )
        session.commit()
        return wallet.json()["id"], payment.id


def test_preview_has_no_writes_then_run_now_posts_once(split_api, pg_session_factory):
    client, user, headers, settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "preview-then-run")
    with pg_session_factory() as session:
        before = (
            session.scalar(select(func.count()).select_from(SplitExecution)),
            session.scalar(select(func.count()).select_from(SplitExecutionItem)),
            session.scalar(select(func.count()).select_from(LedgerTransaction)),
            session.scalar(select(func.count()).select_from(LedgerEntry)),
        )
    preview = client.post(
        "/api/v1/splits/preview", headers=headers, json={"salary_payment_id": str(payment_id)}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["blockers"] == []
    first = preview.json()["items"][0]
    assert first["allocated_kobo"] == 25_000
    assert first["rule_name"] == "Emergency allocation"
    assert first["destination_name"] == "Emergency"
    assert first["destination_balance_kobo"] == 0
    assert first["destination_balance_after_kobo"] == 25_000
    assert preview.json()["salary_balance_kobo"] == 100_000
    with pg_session_factory() as session:
        after = (
            session.scalar(select(func.count()).select_from(SplitExecution)),
            session.scalar(select(func.count()).select_from(SplitExecutionItem)),
            session.scalar(select(func.count()).select_from(LedgerTransaction)),
            session.scalar(select(func.count()).select_from(LedgerEntry)),
        )
    assert before == after

    result = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "manual-run-one"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert result.status_code == 200, result.text
    assert result.json()["execution"]["trigger"] == "manual"
    ran = result.json()["items"][0]
    assert ran["destination_name"] == "Emergency"
    assert ran["destination_balance_kobo"] == 25_000
    assert result.json()["salary_balance_kobo"] == 75_000
    assert (
        client.post(
            "/api/v1/splits/run-now",
            headers=headers | {"Idempotency-Key": "manual-run-one"},
            json={"salary_payment_id": str(payment_id), "confirm": True},
        ).json()["execution"]["id"]
        == result.json()["execution"]["id"]
    )
    assert (
        client.post(
            "/api/v1/splits/preview", headers=headers, json={"salary_payment_id": str(payment_id)}
        ).status_code
        == 409
    )
    with pg_session_factory() as session:
        wallet_account = session.scalar(
            select(LedgerAccount).where(
                LedgerAccount.account_type == "wallet", LedgerAccount.user_id == user.id
            )
        )
        assert wallet_account.cached_balance == 25_000
        posting = session.scalar(
            select(LedgerTransaction).where(
                LedgerTransaction.idempotency_key
                == str(session.scalar(select(SplitExecutionItem.id)))
            )
        )
        assert posting is not None
        assert (
            sum(
                session.scalars(
                    select(LedgerEntry.signed_amount).where(
                        LedgerEntry.transaction_id == posting.id
                    )
                )
            )
            == 0
        )


def test_preview_returns_kyc_and_no_allocation_blockers(split_api, pg_session_factory):
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "preview-blockers")
    with pg_session_factory() as session:
        session.execute(
            update(KycVerification)
            .where(KycVerification.user_id == user.id)
            .values(overall_status="reverification_required")
        )
        session.commit()

    kyc_preview = client.post(
        "/api/v1/splits/preview", headers=headers, json={"salary_payment_id": str(payment_id)}
    )
    assert kyc_preview.status_code == 200, kyc_preview.text
    assert "KYC_REQUIRED" in kyc_preview.json()["blockers"]

    with pg_session_factory() as session:
        session.execute(
            update(KycVerification)
            .where(KycVerification.user_id == user.id)
            .values(overall_status="approved")
        )
        session.execute(
            update(SplitRule).where(SplitRule.user_id == user.id).values(status="paused")
        )
        session.commit()
    empty_preview = client.post(
        "/api/v1/splits/preview", headers=headers, json={"salary_payment_id": str(payment_id)}
    )
    assert empty_preview.status_code == 200, empty_preview.text
    assert "NO_ALLOCATIONS" in empty_preview.json()["blockers"]


def test_inactive_user_gets_split_domain_status(split_api, pg_session_factory):
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "inactive-owner")
    with pg_session_factory() as session:
        session.execute(update(User).where(User.id == user.id).values(status="disabled"))
        session.commit()

    preview = client.post(
        "/api/v1/splits/preview", headers=headers, json={"salary_payment_id": str(payment_id)}
    )
    assert preview.status_code == 200, preview.text
    assert "ACCOUNT_INACTIVE" in preview.json()["blockers"]
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "inactive-run"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 403, run.text
    assert run.json()["error"]["code"] == "ACCOUNT_INACTIVE"


def test_automatic_and_run_now_race_creates_one_execution_and_wallet_posting(
    split_api, pg_session_factory
):
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "race-payment")
    barrier = Barrier(10, timeout=20)

    def run(index: int):
        barrier.wait()
        with pg_session_factory() as session:
            try:
                execution = split_service.execute_split(
                    session,
                    payment_id=payment_id,
                    trigger="automatic" if index % 2 == 0 else "manual",
                    owner_id=split_api[1].id if index % 2 else None,
                    idempotency_key=f"race-key-{index}" if index % 2 else None,
                )
                session.commit()
                return execution.id if execution else None
            except ConflictError:
                session.rollback()
                return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        ids = list(pool.map(run, range(10)))
    winners = {execution_id for execution_id in ids if execution_id is not None}
    assert len(winners) == 1
    with pg_session_factory() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(SplitExecution)
                .where(SplitExecution.salary_payment_id == payment_id)
            )
            == 1
        )
        assert session.scalar(select(func.count()).select_from(SplitExecutionItem)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(LedgerTransaction)
                .where(LedgerTransaction.event_type == "wallet_allocation")
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.sum(LedgerAccount.cached_balance)).where(
                    LedgerAccount.user_id == split_api[1].id,
                    LedgerAccount.account_type.in_(["salary", "wallet"]),
                )
            )
            == 100_000
        )


def test_confirmed_payin_job_executes_eligible_wallet_rules(split_api, pg_session_factory):
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "automatic-job-payment")
    # The split job and the salary email.
    assert run_once(pg_session_factory, _StubEmailProvider()) == 2
    with pg_session_factory() as session:
        execution = session.scalar(
            select(SplitExecution).where(SplitExecution.salary_payment_id == payment_id)
        )
        assert execution is not None
        assert execution.trigger == "automatic"
        job = session.scalar(select(Job).where(Job.job_type == JOB_TYPE_EXECUTE_SPLIT))
        assert job is not None and job.status == "completed"
        assert (
            session.scalar(
                select(func.count())
                .select_from(LedgerTransaction)
                .where(LedgerTransaction.event_type == "wallet_allocation")
            )
            == 1
        )


def test_split_history_lists_and_details_only_own_runs(split_api, pg_session_factory):
    client, user, headers, settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "history-payment")
    run = client.post(
        "/api/v1/splits/run-now",
        headers={**headers, "Idempotency-Key": "history-key"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    execution_id = run.json()["execution"]["id"]

    listing = client.get("/api/v1/splits", headers=headers)
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == execution_id
    assert body["items"][0]["remaining_kobo"] == 75_000

    detail = client.get(f"/api/v1/splits/{execution_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["items"][0]["allocated_kobo"] == 25_000

    other = _create_user(pg_session_factory, email="history-other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)
    assert client.get("/api/v1/splits", headers=other_headers).json()["total"] == 0
    assert client.get(f"/api/v1/splits/{execution_id}", headers=other_headers).status_code == 404
    assert client.get("/api/v1/splits").status_code == 401


def test_run_covers_all_unsplit_payments_with_percentage_of_total(split_api, pg_session_factory):
    client, _user, headers, _settings = split_api
    wallet_id, first_payment = _prepare(split_api, pg_session_factory, "agg-one")
    account = client.post("/api/v1/salary-account", headers=headers).json()
    with pg_session_factory() as session:
        ingest_payment_event(
            session,
            event=PayInWebhookEvent(
                provider="simulator",
                event_key="agg-two",
                event_type="salary.pay_in",
                provider_reference="agg-two",
                account_number=account["account_number"],
                amount_kobo=300_000,
                currency="NGN",
                paid_at=datetime.now(UTC),
                is_confirmed_pay_in=True,
                raw_metadata={"simulated": True},
            ),
        )
        session.commit()
    second = client.post(
        "/api/v1/wallets", headers=headers, json={"name": "Rent", "category": "rent"}
    )
    assert second.status_code == 201, second.text
    pct = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Ten percent",
            "destination_type": "wallet",
            "wallet_id": second.json()["id"],
            "method": "percentage",
            "value": 1000,
            "priority": 2,
        },
    )
    assert pct.status_code == 201, pct.text
    assert (
        client.post(f"/api/v1/rules/{pct.json()['id']}/activate", headers=headers).status_code
        == 200
    )

    # No payment id: the server covers every unsplit payment (100k + 300k = 400k).
    preview = client.post("/api/v1/splits/preview", headers=headers, json={})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["payment_count"] == 2
    assert body["base_amount_kobo"] == 400_000
    assert [i["allocated_kobo"] for i in body["items"]] == [25_000, 40_000]  # 10% of 400k
    assert body["remaining_kobo"] == 335_000

    # Running from the *older* payment id still covers both, once.
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "agg-run"},
        json={"salary_payment_id": str(first_payment), "confirm": True},
    )
    assert run.status_code == 200, run.text
    assert run.json()["payment_count"] == 2
    assert run.json()["salary_balance_kobo"] == 335_000
    again = client.post("/api/v1/splits/preview", headers=headers, json={})
    # Nothing unsplit is left, so the preview now offers the leftover balance.
    assert again.status_code == 200, again.text
    assert again.json()["source"] == "balance"
    assert again.json()["base_amount_kobo"] == 335_000


def test_wallet_totals_and_profile_dates_come_from_the_backend(split_api, pg_session_factory):
    client, _user, headers, _settings = split_api
    wallet_id, payment_id = _prepare(split_api, pg_session_factory, "wallet-totals")
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "totals-run"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    moved = client.post(
        f"/api/v1/wallets/{wallet_id}/move-to-salary",
        headers=headers | {"Idempotency-Key": "totals-move"},
        json={"amount_kobo": 10_000},
    )
    assert moved.status_code == 200, moved.text

    for wallet in (
        client.get(f"/api/v1/wallets/{wallet_id}", headers=headers).json(),
        client.get("/api/v1/wallets", headers=headers).json()["items"][0],
    ):
        assert wallet["balance_kobo"] == 15_000
        assert wallet["total_allocated_kobo"] == 25_000
        assert wallet["total_moved_back_kobo"] == 10_000

    profile = client.put(
        "/api/v1/me/profile",
        headers=headers,
        json={"country": "NG", "phone": "08031234567", "expected_salary_day": 25},
    )
    assert profile.status_code == 200, profile.text
    me = client.get("/api/v1/me", headers=headers).json()
    assert me["created_at"]
    assert me["profile"]["next_expected_salary_date"].endswith("-25")
