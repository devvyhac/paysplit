"""Run Now over the leftover salary-account balance, once every salary payment has been split."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Barrier

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from tests.integration.test_salary_collection import _auth_headers, _create_user, _StubEmailProvider
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

from paysplit.adapters.payment.port import PayInWebhookEvent
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.common.errors import ConflictError
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc.models import KycVerification, TransactionLimit
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from paysplit.modules.notifications.models import Notification
from paysplit.modules.splits import service as split_service
from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecution
from paysplit.modules.webhooks.service import ingest_payment_event
from paysplit.worker import run_once

PREVIEW = "/api/v1/splits/preview"
RUN = "/api/v1/splits/run-now"


def _rule(client, headers, *, priority, method, value, wallet_id=None, beneficiary_id=None):
    kind = "wallet" if wallet_id else "beneficiary"
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": f"{kind} rule {priority}",
            "destination_type": kind,
            "method": method,
            "value": value,
            "priority": priority,
        }
        | ({"wallet_id": wallet_id} if wallet_id else {"beneficiary_id": beneficiary_id}),
    )
    assert rule.status_code == 201, rule.text
    assert (
        client.post(f"/api/v1/rules/{rule.json()['id']}/activate", headers=headers).status_code
        == 200
    )
    return rule.json()["id"]


def _beneficiary(client, headers) -> str:
    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Landlord",
            "category": "rent",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _split_salary(split_api, pg_session_factory, reference: str) -> str:  # noqa: F811
    """One salary of 100,000 with 25,000 to a wallet, already split: 75,000 is left."""
    client, _user, headers, _settings = split_api
    wallet_id, payment_id = _prepare(split_api, pg_session_factory, reference)
    run = client.post(
        RUN,
        headers=headers | {"Idempotency-Key": f"{reference}-salary"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    return wallet_id


def _pay_in(session, user_id, reference: str, amount: int) -> None:
    account = session.scalar(select(CollectionAccount).where(CollectionAccount.user_id == user_id))
    assert (
        ingest_payment_event(
            session,
            event=PayInWebhookEvent(
                provider="simulator",
                event_key=reference,
                event_type="salary.pay_in",
                provider_reference=reference,
                account_number=account.account_number,
                amount_kobo=amount,
                currency="NGN",
                paid_at=datetime.now(UTC),
                is_confirmed_pay_in=True,
                raw_metadata={"simulated": True},
            ),
        )
        == "credited"
    )


def _preview(client, headers) -> dict:
    response = client.post(PREVIEW, headers=headers, json={})
    assert response.status_code == 200, response.text
    return response.json()


def _run(client, headers, token: str, key: str):
    return client.post(
        RUN,
        headers=headers | {"Idempotency-Key": key},
        json={"plan_token": token, "confirm": True},
    )


def _salary_balance(pg_session_factory, user_id) -> int:
    with pg_session_factory() as session:
        return session.scalar(
            select(LedgerAccount.cached_balance).where(
                LedgerAccount.user_id == user_id, LedgerAccount.account_type == "salary"
            )
        )


def _count(pg_session_factory, model) -> int:
    with pg_session_factory() as session:
        return session.scalar(select(func.count()).select_from(model))


def _assert_ledger_balanced(pg_session_factory) -> None:
    with pg_session_factory() as session:
        unbalanced = session.execute(
            select(LedgerEntry.transaction_id)
            .group_by(LedgerEntry.transaction_id)
            .having(func.sum(LedgerEntry.signed_amount) != 0)
        ).all()
        assert unbalanced == []
        for account_id in session.scalars(select(LedgerAccount.id)):
            assert ledger_service.verify_account(session, account_id).is_balanced


@contextmanager
def _verified_limits(pg_session_factory, **caps):
    """Tier limits survive the table reset between tests, so put them back."""
    with pg_session_factory() as session:
        row = session.scalar(select(TransactionLimit).where(TransactionLimit.tier == "verified"))
        before = {name: getattr(row, name) for name in caps}
        for name, value in caps.items():
            setattr(row, name, value)
        session.commit()
    try:
        yield
    finally:
        with pg_session_factory() as session:
            session.execute(
                update(TransactionLimit).where(TransactionLimit.tier == "verified").values(**before)
            )
            session.commit()


def test_leftover_balance_is_previewed_then_split_and_shows_everywhere(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    wallet_id = _split_salary(split_api, pg_session_factory, "leftover")
    beneficiary_id = _beneficiary(client, headers)
    _rule(
        client, headers, priority=2, method="percentage", value=1000, beneficiary_id=beneficiary_id
    )

    before = _count(pg_session_factory, LedgerTransaction)
    preview = _preview(client, headers)
    assert _count(pg_session_factory, LedgerTransaction) == before
    assert _count(pg_session_factory, SplitExecution) == 1
    assert preview["source"] == "balance"
    assert preview["salary_payment_id"] is None
    assert preview["blockers"] == []
    assert preview["payment_count"] == 0
    assert preview["base_amount_kobo"] == preview["salary_balance_kobo"] == 75_000
    # Fixed 25,000, then 10% of the 75,000 leftover.
    assert [i["allocated_kobo"] for i in preview["items"]] == [25_000, 7_500]
    assert preview["remaining_kobo"] == 42_500

    run = _run(client, headers, preview["plan_token"], "leftover-run")
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["source"] == "balance"
    assert body["salary_payment_id"] is None
    assert body["payment_count"] == 0
    assert body["execution"]["trigger"] == "manual"
    assert body["salary_balance_kobo"] == 42_500
    assert [i["status"] for i in body["items"]] == ["success", "pending"]
    execution_id = body["execution"]["id"]

    run_once(
        pg_session_factory,
        _StubEmailProvider(),
        batch_size=20,
        transfer_provider=SimulatedPaymentAdapter({}),
    )
    detail = client.get(f"/api/v1/splits/{execution_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["execution"]["status"] == "successful"
    assert detail.json()["source"] == "balance"
    history = client.get("/api/v1/splits", headers=headers).json()
    assert [(r["source"], r["salary_payment_id"] is None) for r in history["items"]] == [
        ("balance", True),
        ("salary", False),
    ]

    rows = client.get("/api/v1/transactions", headers=headers).json()["items"]
    transfer = next(r for r in rows if r["type"] == "beneficiary_transfer")
    assert transfer["amount_kobo"] == 7_500
    receipt = client.get(f"/api/v1/transactions/{transfer['id']}/receipt", headers=headers)
    assert receipt.status_code == 200, receipt.text
    dashboard = client.get("/api/v1/dashboard", headers=headers).json()
    assert dashboard["remaining_salary_kobo"] == 42_500
    assert dashboard["salary_received_kobo"] == (
        dashboard["allocated_kobo"]
        + dashboard["pending_payouts_kobo"]
        + dashboard["remaining_salary_kobo"]
        - dashboard["wallet_returned_kobo"]
    )
    assert dashboard["wallets"][0]["id"] == wallet_id
    assert dashboard["total_wallet_balance_kobo"] == 50_000
    export = client.get("/api/v1/me/export", headers=headers)
    assert export.status_code == 200, export.text
    assert sum(t["amount_kobo"] for t in export.json()["transactions"]) == 100_000 + 57_500
    with pg_session_factory() as session:
        assert session.scalar(
            select(Notification.id).where(
                Notification.user_id == user.id, Notification.type == "payout_succeeded"
            )
        )
        admin = session.get(User, user.id)
        admin.role = "admin"
        session.commit()
        session.refresh(admin)
    admin_headers = _auth_headers(admin, split_api[3].JWT_SECRET)
    overview = client.get("/api/v1/admin/overview", headers=admin_headers)
    assert overview.status_code == 200, overview.text
    assert sum(overview.json()["split_executions_by_status"].values()) == 2
    payments = client.get("/api/v1/admin/salary-payments", headers=admin_headers)
    assert payments.status_code == 200, payments.text
    assert payments.json()["items"][0]["split_status"] == "successful"
    _assert_ledger_balanced(pg_session_factory)


def test_a_balance_run_does_not_hide_the_next_salary(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    _split_salary(split_api, pg_session_factory, "next-salary")
    token = _preview(client, headers)["plan_token"]
    assert _run(client, headers, token, "next-salary-balance").status_code == 200
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=20)  # drain older jobs

    with pg_session_factory() as session:
        _pay_in(session, user.id, "next-salary-2", 60_000)
        session.commit()
    preview = _preview(client, headers)
    assert preview["source"] == "salary"
    assert preview["plan_token"] is None
    assert preview["base_amount_kobo"] == 60_000

    run_once(pg_session_factory, _StubEmailProvider(), batch_size=20)  # automatic split
    with pg_session_factory() as session:
        automatic = session.scalars(
            select(SplitExecution).where(SplitExecution.trigger == "automatic")
        ).one()
        assert automatic.base_amount_kobo == 60_000


def test_replay_returns_the_same_run_and_a_preview_is_single_use(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    wallet_id = _split_salary(split_api, pg_session_factory, "replay")
    token = _preview(client, headers)["plan_token"]
    first = _run(client, headers, token, "replay-key")
    assert first.status_code == 200, first.text
    again = _run(client, headers, token, "replay-key")
    assert again.json()["execution"]["id"] == first.json()["execution"]["id"]
    assert _salary_balance(pg_session_factory, user.id) == 50_000

    new_token = _preview(client, headers)["plan_token"]
    assert new_token != token
    reused_key = _run(client, headers, new_token, "replay-key")
    assert reused_key.status_code == 409
    assert reused_key.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    # Put the balance back to the previewed 75,000: the old preview must still be spent.
    moved = client.post(
        f"/api/v1/wallets/{wallet_id}/move-to-salary",
        headers=headers | {"Idempotency-Key": "replay-move"},
        json={"amount_kobo": 25_000},
    )
    assert moved.status_code == 200, moved.text
    stale = _run(client, headers, token, "replay-other-key")
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "PREVIEW_STALE"
    assert _salary_balance(pg_session_factory, user.id) == 75_000
    assert _count(pg_session_factory, SplitExecution) == 2


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_confirmations_split_once(split_api, pg_session_factory, same_key):  # noqa: F811
    client, user, headers, settings = split_api
    _split_salary(split_api, pg_session_factory, f"concurrent-{same_key}")
    token = _preview(client, headers)["plan_token"]
    barrier = Barrier(6)

    def confirm(index: int) -> str:
        barrier.wait()
        with pg_session_factory() as session:
            try:
                execution = split_service.execute_balance_split(
                    session,
                    owner_id=user.id,
                    plan_token=token,
                    idempotency_key="together" if same_key else f"together-{index}",
                    pii_encryption_key=settings.PII_ENCRYPTION_KEY,
                )
            except ConflictError as exc:
                return exc.code
            session.commit()
            return str(execution.id)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(confirm, range(6)))

    if same_key:
        assert len(set(results)) == 1 and results[0] != "PREVIEW_STALE"
    else:
        assert results.count("PREVIEW_STALE") == 5
    assert _count(pg_session_factory, SplitExecution) == 2
    assert _salary_balance(pg_session_factory, user.id) == 50_000
    _assert_ledger_balanced(pg_session_factory)


def test_salary_arriving_during_confirmation_makes_the_preview_stale(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, settings = split_api
    _split_salary(split_api, pg_session_factory, "race-salary")
    token = _preview(client, headers)["plan_token"]

    def confirm() -> str:
        with pg_session_factory() as session:
            try:
                split_service.execute_balance_split(
                    session,
                    owner_id=user.id,
                    plan_token=token,
                    idempotency_key="race",
                    pii_encryption_key=settings.PII_ENCRYPTION_KEY,
                )
            except ConflictError as exc:
                return exc.code
            session.commit()
            return "ran"

    with ThreadPoolExecutor(max_workers=1) as pool, pg_session_factory() as session:
        _pay_in(session, user.id, "race-salary-2", 60_000)  # credited but not yet committed
        waiting = pool.submit(confirm)
        time.sleep(0.5)
        assert not waiting.done()
        session.commit()
        assert waiting.result(timeout=10) == "PREVIEW_STALE"
    assert _salary_balance(pg_session_factory, user.id) == 135_000


def test_changed_rules_or_bank_details_reject_the_preview(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    _split_salary(split_api, pg_session_factory, "changed")
    beneficiary_id = _beneficiary(client, headers)
    rule_id = _rule(
        client, headers, priority=2, method="fixed", value=10_000, beneficiary_id=beneficiary_id
    )

    def rejected(token: str, key: str) -> None:
        response = _run(client, headers, token, key)
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "PREVIEW_STALE"

    token = _preview(client, headers)["plan_token"]
    patched = client.patch(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=headers,
        json={"account_number": "9876543210"},
    )
    assert patched.status_code == 200, patched.text
    rejected(token, "changed-bank")

    token = _preview(client, headers)["plan_token"]
    assert client.post(f"/api/v1/rules/{rule_id}/pause", headers=headers).status_code == 200
    rejected(token, "changed-rule")
    assert _salary_balance(pg_session_factory, user.id) == 75_000
    assert _count(pg_session_factory, BeneficiaryTransfer) == 0


def test_run_request_needs_confirmation_and_one_source(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, _settings = split_api
    _split_salary(split_api, pg_session_factory, "request-shape")
    token = _preview(client, headers)["plan_token"]
    key = headers | {"Idempotency-Key": "shape"}
    unconfirmed = client.post(RUN, headers=key, json={"plan_token": token, "confirm": False})
    assert unconfirmed.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    neither = client.post(RUN, headers=key, json={"confirm": True})
    assert neither.json()["error"]["code"] == "INVALID_RUN_REQUEST"
    assert client.post(
        RUN, headers=headers, json={"plan_token": token, "confirm": True}
    ).is_client_error
    # A key already spent on a salary run cannot start a balance run.
    spent = _run(client, headers, token, "request-shape-salary")
    assert spent.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _count(pg_session_factory, SplitExecution) == 1


def test_another_user_cannot_use_a_preview(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, settings = split_api
    _split_salary(split_api, pg_session_factory, "foreign")
    token = _preview(client, headers)["plan_token"]
    other = _create_user(pg_session_factory, email="other-balance@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)
    stolen = _run(client, other_headers, token, "stolen")
    assert stolen.status_code == 409
    empty = client.post(PREVIEW, headers=other_headers, json={})
    assert empty.json()["error"]["code"] == "NO_UNSPLIT_PAYMENT"
    assert _salary_balance(pg_session_factory, user.id) == 75_000


@pytest.mark.parametrize(
    ("caps", "wording"),
    [
        ({"per_transfer_cap_kobo": 24_000}, "per-transfer"),
        # 25,000 was already spent today and this month by the salary run.
        ({"daily_cap_kobo": 40_000}, "daily"),
        ({"monthly_cap_kobo": 40_000}, "monthly"),
    ],
)
def test_limits_block_a_balance_run_with_a_message(
    split_api,  # noqa: F811
    pg_session_factory,
    caps,
    wording,
):
    client, user, headers, _settings = split_api
    _split_salary(split_api, pg_session_factory, f"limit-{wording}")
    with _verified_limits(pg_session_factory, **caps):
        preview = _preview(client, headers)
        assert preview["blockers"] == ["TIER_LIMIT_EXCEEDED"]
        assert wording in preview["limit_message"]
        assert "Emergency allocation" in preview["limit_message"]
        run = _run(client, headers, preview["plan_token"], f"limit-{wording}")
    assert run.status_code == 403, run.text
    assert run.json()["error"]["code"] == "TIER_LIMIT_EXCEEDED"
    assert wording in run.json()["error"]["message"]
    assert _salary_balance(pg_session_factory, user.id) == 75_000
    assert _count(pg_session_factory, SplitExecution) == 1


@pytest.mark.parametrize("problem", ["kyc", "account"])
def test_eligibility_is_rechecked_at_confirmation(
    split_api,  # noqa: F811
    pg_session_factory,
    problem,
):
    client, user, headers, _settings = split_api
    _split_salary(split_api, pg_session_factory, f"eligibility-{problem}")
    token = _preview(client, headers)["plan_token"]
    with pg_session_factory() as session:
        if problem == "kyc":
            session.execute(
                update(KycVerification)
                .where(KycVerification.user_id == user.id)
                .values(overall_status="reverification_required")
            )
        else:
            session.execute(
                update(CollectionAccount)
                .where(CollectionAccount.user_id == user.id)
                .values(status="failed")
            )
        session.commit()
    run = _run(client, headers, token, "eligibility")
    assert run.status_code == 403, run.text
    expected = "KYC_REQUIRED" if problem == "kyc" else "ACCOUNT_INACTIVE"
    assert run.json()["error"]["code"] == expected
    assert expected in _preview(client, headers)["blockers"]
    assert _salary_balance(pg_session_factory, user.id) == 75_000


def test_reserved_payouts_are_unavailable_and_a_failed_one_can_be_retried(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    _split_salary(split_api, pg_session_factory, "reserved")
    beneficiary_id = _beneficiary(client, headers)
    _rule(client, headers, priority=2, method="fixed", value=40_000, beneficiary_id=beneficiary_id)
    first = _run(client, headers, _preview(client, headers)["plan_token"], "reserved-one")
    assert first.status_code == 200, first.text

    # 25,000 to the wallet and 40,000 reserved: only 10,000 is left to split.
    preview = _preview(client, headers)
    assert preview["base_amount_kobo"] == 10_000
    assert [i["allocated_kobo"] for i in preview["items"]] == [0, 0]
    assert preview["blockers"] == ["NO_ALLOCATIONS"]
    refused = _run(client, headers, preview["plan_token"], "reserved-two")
    assert refused.json()["error"]["code"] == "NO_ALLOCATIONS"

    with pg_session_factory() as session:
        reference = session.scalar(select(BeneficiaryTransfer.reference))
    provider = SimulatedPaymentAdapter({reference: "failed"})
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=20, transfer_provider=provider)
    assert _salary_balance(pg_session_factory, user.id) == 50_000
    retried = client.post(
        f"/api/v1/splits/{first.json()['execution']['id']}/retry-failed", headers=headers
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["source"] == "balance"
    assert retried.json()["salary_balance_kobo"] == 10_000
    run_once(
        pg_session_factory,
        _StubEmailProvider(),
        batch_size=20,
        transfer_provider=SimulatedPaymentAdapter({}),
    )
    detail = client.get(f"/api/v1/splits/{first.json()['execution']['id']}", headers=headers)
    assert detail.json()["execution"]["status"] == "successful"
    with pg_session_factory() as session:
        kinds = set(session.scalars(select(Notification.type)))
    assert {"payout_failed", "payout_succeeded"} <= kinds
    _assert_ledger_balanced(pg_session_factory)


def test_database_refuses_an_automatic_run_without_a_salary_payment(
    split_api,  # noqa: F811
    pg_session_factory,
):
    _client, user, _headers, _settings = split_api
    with pg_session_factory() as session:
        session.add(
            SplitExecution(
                user_id=user.id,
                salary_payment_id=None,
                trigger="automatic",
                funding_provenance="simulated",
                base_amount_kobo=1,
                available_amount_kobo=1,
                remaining_kobo=0,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
