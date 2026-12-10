"""PostgreSQL recovery coverage for reserved beneficiary transfers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from tests.integration.test_salary_collection import _StubEmailProvider
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

from paysplit.adapters.payment.port import (
    OTP_REQUIRED_DETAIL,
    PaymentProviderError,
    TransferOutcomeEvent,
    TransferResult,
)
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.core.ledger_rules import AccountType
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger.models import LedgerAccount, LedgerTransaction
from paysplit.modules.ledger.service import get_or_create_system_account
from paysplit.modules.splits.models import (
    AWAITING_APPROVAL_REASON,
    BeneficiaryTransfer,
    SplitExecution,
    SplitExecutionItem,
    TransferAttempt,
)
from paysplit.modules.splits.service import _usage
from paysplit.modules.splits.transfers import apply_outcome
from paysplit.modules.webhooks.service import ingest_transfer_outcome
from paysplit.worker import Job, run_once


def test_timeout_recovery_and_verified_reversal_are_idempotent(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "transfer-timeout")
    beneficiary_response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Rent",
            "category": "rent",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    )
    assert beneficiary_response.status_code == 201, beneficiary_response.text
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Rent payout",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary_response.json()["id"],
            "method": "fixed",
            "value": 20_000,
            "priority": 2,
        },
    )
    assert rule.status_code == 201, rule.text
    assert (
        client.post(f"/api/v1/rules/{rule.json()['id']}/activate", headers=headers).status_code
        == 200
    )

    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "transfer-run"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    assert run.json()["execution"]["status"] == "pending"
    assert any(
        item["destination_type"] == "beneficiary" and item["status"] == "pending"
        for item in run.json()["items"]
    )
    replay = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "transfer-run"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["execution"]["id"] == run.json()["execution"]["id"]

    with pg_session_factory() as session:
        transfer = session.scalar(
            select(BeneficiaryTransfer).where(BeneficiaryTransfer.user_id == user.id)
        )
        assert transfer is not None
        reference = transfer.reference
        pending = get_or_create_system_account(session, AccountType.PENDING_PAYOUT)
        assert pending.cached_balance == 20_000
        reservation = session.get(LedgerTransaction, transfer.reservation_transaction_id)
        assert sum(entry.signed_amount for entry in reservation.entries) == 0
        salary = session.scalar(
            select(CollectionAccount).where(CollectionAccount.user_id == user.id)
        )
        salary_ledger = session.get(LedgerAccount, salary.ledger_account_id)
        assert salary_ledger.cached_balance == 55_000
    provider = SimulatedPaymentAdapter({reference: "timeout"})
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)
    with pg_session_factory() as session:
        verification_job = session.scalar(
            select(Job).where(Job.idempotency_key.like(f"verify:{transfer.id}:%"))
        )
        assert verification_job is not None
        verification_job.run_at = datetime.now(UTC)
        session.commit()
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)
    assert provider.calls == ["transfer", "verify_transfer"]

    with pg_session_factory() as session:
        transfer = session.scalar(
            select(BeneficiaryTransfer).where(BeneficiaryTransfer.reference == reference)
        )
        assert transfer.status == "success"
        execution = session.get(SplitExecution, run.json()["execution"]["id"])
        assert execution.status in {"successful", "partially_completed"}
        pending = get_or_create_system_account(session, AccountType.PENDING_PAYOUT)
        assert pending.cached_balance == 0
        reversal = TransferOutcomeEvent(
            provider="simulator",
            event_key="transfer-reversed-1",
            event_type="transfer.reversed",
            reference=reference,
            outcome="reversed",
            provider_transfer_id=transfer.provider_transfer_id,
        )
        assert ingest_transfer_outcome(session, event=reversal) == "processed"
        session.commit()
    with pg_session_factory() as session:
        assert ingest_transfer_outcome(session, event=reversal) == "duplicate"
        out_of_order = TransferOutcomeEvent(
            provider="simulator",
            event_key="transfer-success-late",
            event_type="transfer.success",
            reference=reference,
            outcome="success",
            provider_transfer_id=transfer.provider_transfer_id,
        )
        assert ingest_transfer_outcome(session, event=out_of_order) == "processed"
        session.commit()
        current = session.scalar(
            select(BeneficiaryTransfer).where(BeneficiaryTransfer.reference == reference)
        )
        assert current.status == "reversed"
        assert current.reversal_transaction_id is not None
        assert current.release_transaction_id is None
        reversal_tx = session.get(LedgerTransaction, current.reversal_transaction_id)
        assert sum(entry.signed_amount for entry in reversal_tx.entries) == 0
        salary = session.scalar(
            select(CollectionAccount).where(CollectionAccount.user_id == user.id)
        )
        salary_ledger = session.get(LedgerAccount, salary.ledger_account_id)
        assert salary_ledger.cached_balance == 75_000
        now = datetime.now(UTC)
        current.reserved_at = now - timedelta(days=40)
        current.succeeded_at = now - timedelta(days=40)
        session.flush()
        assert _usage(session, user.id, now) == (25_000, 25_000)
        current.status = "processing"
        session.flush()
        assert _usage(session, user.id, now) == (45_000, 45_000)

    _wallet_id, second_payment_id = _prepare(split_api, pg_session_factory, "transfer-failure")
    second_run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "transfer-run-failure"},
        json={"salary_payment_id": str(second_payment_id), "confirm": True},
    )
    assert second_run.status_code == 200, second_run.text
    with pg_session_factory() as session:
        second_transfer = session.scalar(
            select(BeneficiaryTransfer).where(
                BeneficiaryTransfer.execution_item_id.in_(
                    select(SplitExecutionItem.id).where(
                        SplitExecutionItem.execution_id == second_run.json()["execution"]["id"]
                    )
                )
            )
        )
        assert second_transfer is not None
        failed_reference = second_transfer.reference
    failed_provider = SimulatedPaymentAdapter({failed_reference: "failed"})
    run_once(
        pg_session_factory,
        _StubEmailProvider(),
        batch_size=10,
        transfer_provider=failed_provider,
    )
    with pg_session_factory() as session:
        failed_transfer = session.scalar(
            select(BeneficiaryTransfer).where(BeneficiaryTransfer.reference == failed_reference)
        )
        assert failed_transfer.status == "failed"
        assert failed_transfer.release_transaction_id is not None
        assert failed_transfer.settlement_transaction_id is None
        release = session.get(LedgerTransaction, failed_transfer.release_transaction_id)
        assert sum(entry.signed_amount for entry in release.entries) == 0


def test_concurrent_run_replay_reserves_one_beneficiary_transfer(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "transfer-concurrent")
    beneficiary_response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Rent",
            "category": "rent",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    )
    assert beneficiary_response.status_code == 201, beneficiary_response.text
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Rent payout",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary_response.json()["id"],
            "method": "fixed",
            "value": 20_000,
            "priority": 2,
        },
    )
    assert rule.status_code == 201, rule.text
    activated = client.post(f"/api/v1/rules/{rule.json()['id']}/activate", headers=headers)
    assert activated.status_code == 200, activated.text

    def run_once(_index: int) -> tuple[int, str | None]:
        response = client.post(
            "/api/v1/splits/run-now",
            headers=headers | {"Idempotency-Key": "concurrent-transfer-run"},
            json={"salary_payment_id": str(payment_id), "confirm": True},
        )
        return response.status_code, response.json().get("execution", {}).get("id")

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(run_once, range(10)))
    assert {status for status, _execution_id in results} == {200}
    assert len({execution_id for _status, execution_id in results}) == 1
    with pg_session_factory() as session:
        execution = session.scalar(
            select(SplitExecution).where(SplitExecution.salary_payment_id == payment_id)
        )
        transfers = session.scalar(
            select(func.count())
            .select_from(BeneficiaryTransfer)
            .where(BeneficiaryTransfer.user_id == user.id)
        )
        assert execution is not None
        assert transfers == 1


def test_retry_resends_only_failed_payouts(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    wallet_id, payment_id = _prepare(split_api, pg_session_factory, "transfer-retry")
    beneficiary = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Rent",
            "category": "rent",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    )
    assert beneficiary.status_code == 201, beneficiary.text
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Rent payout",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary.json()["id"],
            "method": "fixed",
            "value": 20_000,
            "priority": 2,
        },
    )
    assert rule.status_code == 201, rule.text
    client.post(f"/api/v1/rules/{rule.json()['id']}/activate", headers=headers)
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "retry-run"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    execution_id = run.json()["execution"]["id"]
    retry_url = f"/api/v1/splits/{execution_id}/retry-failed"

    # Nothing has failed yet, so there is nothing to resend.
    early = client.post(retry_url, headers=headers)
    assert early.status_code == 409, early.text
    assert early.json()["error"]["code"] == "NOTHING_TO_RETRY"

    def _transfers():
        with pg_session_factory() as session:
            return list(
                session.scalars(
                    select(BeneficiaryTransfer)
                    .where(BeneficiaryTransfer.user_id == user.id)
                    .order_by(BeneficiaryTransfer.reserved_at)
                )
            )

    def _salary_balance():
        with pg_session_factory() as session:
            account = session.scalar(
                select(CollectionAccount).where(CollectionAccount.user_id == user.id)
            )
            return session.get(LedgerAccount, account.ledger_account_id).cached_balance

    first = _transfers()[0]
    provider = SimulatedPaymentAdapter({first.reference: "failed"})
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)
    assert _transfers()[0].status == "failed"
    assert _salary_balance() == 75_000  # 100k less the 25k wallet share; the payout came back

    retried = client.post(retry_url, headers=headers)
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["execution"]["status"] == "pending"
    assert [i["status"] for i in body["items"]] == ["success", "pending"]
    assert _salary_balance() == 55_000
    again = client.post(retry_url, headers=headers)
    assert again.status_code == 409, again.text

    attempts = _transfers()
    assert [t.status for t in attempts] == ["failed", "pending"]
    assert attempts[1].reference == f"{first.reference}_2"

    def _history(**params):
        response = client.get("/api/v1/transactions", headers=headers, params=params)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    # The new attempt is listed as retrying until it finishes; the stored status is unchanged.
    (retrying,) = _history(status="retrying")
    assert (retrying["reference"], retrying["category"]) == (f"{first.reference}_2", "rent")
    assert retrying["receipt_available"] is False
    assert _history(status="pending") == []
    detail = client.get(f"/api/v1/transactions/{retrying['id']}", headers=headers).json()
    assert detail["status"] == "retrying"
    assert detail["status_note"]
    dashboard = client.get("/api/v1/dashboard", headers=headers).json()
    assert dashboard["pending_payouts_kobo"] == 20_000
    today = datetime.now(UTC).date().isoformat()
    statement = client.get(
        "/api/v1/transactions/statement", headers=headers, params={"from": today, "to": today}
    )
    assert "# total_pending_kobo,20000" in statement.text
    # Recategorising the beneficiary leaves history alone.
    changed = client.patch(
        f"/api/v1/beneficiaries/{beneficiary.json()['id']}",
        headers=headers,
        json={"category": "family"},
    )
    assert changed.status_code == 200, changed.text
    assert {t["category"] for t in _history(type="beneficiary_transfer")} == {"rent"}

    # A late duplicate of the first failure must not disturb the new attempt.
    with pg_session_factory() as session:
        apply_outcome(
            session, reference=first.reference, outcome="failed", source_provider="simulator"
        )
        session.commit()
    assert _salary_balance() == 55_000
    with pg_session_factory() as session:
        items = session.scalars(
            select(SplitExecutionItem)
            .where(SplitExecutionItem.execution_id == execution_id)
            .order_by(SplitExecutionItem.ordinal)
        )
        assert [i.status for i in items] == ["success", "pending"]

    run_once(pg_session_factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)
    assert [t.status for t in _transfers()] == ["failed", "success"]
    done = client.get(f"/api/v1/splits/{execution_id}", headers=headers).json()
    assert done["execution"]["status"] == "successful"
    wallet = client.get(f"/api/v1/wallets/{wallet_id}", headers=headers).json()
    assert wallet["balance_kobo"] == 25_000  # the wallet share was not paid twice
    history = client.get("/api/v1/transactions?type=beneficiary_transfer", headers=headers).json()
    assert [(t["status"], t["reference"]) for t in history["items"]] == [
        ("success", f"{first.reference}_2"),
        ("failed", first.reference),
    ]
    assert _history(status="retrying") == []


def test_retry_skips_payouts_of_deleted_rules(split_api, pg_session_factory):  # noqa: F811
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "transfer-deleted-rule")
    rule_ids = []
    for priority, (name, amount) in enumerate((("Rent", 20_000), ("Allowance", 10_000)), 2):
        beneficiary = client.post(
            "/api/v1/beneficiaries",
            headers=headers,
            json={
                "name": name,
                "category": "rent",
                "bank_code": "058",
                "bank_name": "Guaranty Trust Bank",
                "account_number": f"012345678{priority}",
            },
        )
        assert beneficiary.status_code == 201, beneficiary.text
        rule = client.post(
            "/api/v1/rules",
            headers=headers,
            json={
                "name": name,
                "destination_type": "beneficiary",
                "beneficiary_id": beneficiary.json()["id"],
                "method": "fixed",
                "value": amount,
                "priority": priority,
            },
        )
        assert rule.status_code == 201, rule.text
        rule_ids.append(rule.json()["id"])
        client.post(f"/api/v1/rules/{rule_ids[-1]}/activate", headers=headers)
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "deleted-rule-run"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    run_url = f"/api/v1/splits/{run.json()['execution']['id']}"

    def _transfers():
        with pg_session_factory() as session:
            return list(
                session.scalars(
                    select(BeneficiaryTransfer).where(BeneficiaryTransfer.user_id == user.id)
                )
            )

    provider = SimulatedPaymentAdapter({t.reference: "failed" for t in _transfers()})
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)
    assert [t.status for t in _transfers()] == ["failed", "failed"]

    def _retryable():
        items = client.get(run_url, headers=headers).json()["items"]
        return {i["rule_name"]: i["retryable"] for i in items if i["status"] == "failed"}

    assert _retryable() == {"Rent": True, "Allowance": True}
    assert client.delete(f"/api/v1/rules/{rule_ids[1]}", headers=headers).status_code == 200
    assert _retryable() == {"Rent": True, "Allowance": False}

    retried = client.post(f"{run_url}/retry-failed", headers=headers)
    assert retried.status_code == 200, retried.text
    statuses = {i["rule_name"]: i["status"] for i in retried.json()["items"]}
    assert (statuses["Rent"], statuses["Allowance"]) == ("pending", "failed")
    assert sorted(t.amount_kobo for t in _transfers()) == [10_000, 20_000, 20_000]

    # With every failed payout's rule deleted there is nothing left to resend.
    run_once(
        pg_session_factory,
        _StubEmailProvider(),
        batch_size=10,
        transfer_provider=SimulatedPaymentAdapter(
            {t.reference: "failed" for t in _transfers() if t.status == "pending"}
        ),
    )
    assert client.delete(f"/api/v1/rules/{rule_ids[0]}", headers=headers).status_code == 200
    nothing = client.post(f"{run_url}/retry-failed", headers=headers)
    assert nothing.status_code == 409, nothing.text
    assert nothing.json()["error"]["code"] == "NOTHING_TO_RETRY"
    assert len(_transfers()) == 3


class _HeldForApproval(SimulatedPaymentAdapter):
    """Answers like Paystack with transfer OTP on; `answer` is what the next lookup gets."""

    answer = "otp"

    def transfer(self, *, reference: str, **_kwargs):
        self.calls.append("transfer")
        return TransferResult(reference, "processing", "otp_1", OTP_REQUIRED_DETAIL)

    def verify_transfer(self, *, reference: str):
        self.calls.append("verify_transfer")
        if self.answer == "not_found":
            raise PaymentProviderError(code="TRANSFER_NOT_FOUND", message="none")
        if self.answer == "otp":
            return TransferResult(reference, "processing", "otp_1", OTP_REQUIRED_DETAIL)
        return TransferResult(reference, self.answer, "otp_1", "pending")


def _run_payout(split_api, factory, tag: str) -> str:  # noqa: F811
    """Split 100k into a 25k wallet share and a 20k bank payout; return the run id."""
    client, _user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, factory, tag)
    beneficiary = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Rent",
            "category": "rent",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    )
    assert beneficiary.status_code == 201, beneficiary.text
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Rent payout",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary.json()["id"],
            "method": "fixed",
            "value": 20_000,
            "priority": 2,
        },
    )
    assert rule.status_code == 201, rule.text
    client.post(f"/api/v1/rules/{rule.json()['id']}/activate", headers=headers)
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": tag},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    return run.json()["execution"]["id"]


def _money(factory, user_id) -> tuple[int, int]:
    """Salary-account and pending-payout balances."""
    with factory() as session:
        account = session.scalar(
            select(CollectionAccount).where(CollectionAccount.user_id == user_id)
        )
        salary = session.get(LedgerAccount, account.ledger_account_id).cached_balance
        pending = get_or_create_system_account(session, AccountType.PENDING_PAYOUT)
        return salary, pending.cached_balance


def _look_up_now(factory, provider) -> None:
    with factory() as session:
        session.execute(update(Job).where(Job.status == "pending").values(run_at=datetime.now(UTC)))
        session.commit()
    run_once(factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)


def test_payout_held_for_otp_stays_reserved_until_the_provider_decides(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    run_url = f"/api/v1/splits/{_run_payout(split_api, pg_session_factory, 'otp-held')}"
    provider = _HeldForApproval()
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)

    def _seen() -> tuple[str, str | None, bool, str, str | None]:
        item = client.get(run_url, headers=headers).json()["items"][1]
        (row,) = client.get(
            "/api/v1/transactions?type=beneficiary_transfer", headers=headers
        ).json()["items"]
        detail = client.get(f"/api/v1/transactions/{row['id']}", headers=headers).json()
        return (
            item["status"],
            item["reason"],
            item["retryable"],
            detail["status"],
            detail["status_note"],
        )

    def _assert_waiting() -> None:
        item_status, reason, retryable, status, note = _seen()
        assert (item_status, reason, retryable) == ("pending", AWAITING_APPROVAL_REASON, False)
        assert status == "processing" and "waiting for approval" in note
        assert _money(pg_session_factory, user.id) == (55_000, 20_000)

    _assert_waiting()
    retry = client.post(f"{run_url}/retry-failed", headers=headers)
    assert retry.status_code == 409, retry.text
    _look_up_now(pg_session_factory, provider)
    _assert_waiting()

    # However long the provider says it has no such transfer, it did once hold it.
    with pg_session_factory() as session:
        session.execute(
            update(TransferAttempt).values(created_at=datetime.now(UTC) - timedelta(days=1))
        )
        session.commit()
    provider.answer = "not_found"
    for _ in range(4):
        _look_up_now(pg_session_factory, provider)
    _assert_waiting()

    provider.answer = "processing"  # approved, not yet paid
    _look_up_now(pg_session_factory, provider)
    _item_status, reason, _retryable, status, note = _seen()
    assert (reason, status) == (None, "processing")
    assert "waiting for approval" not in note

    provider.answer = "success"
    _look_up_now(pg_session_factory, provider)
    assert _seen()[:4] == ("success", None, False, "success")
    assert _money(pg_session_factory, user.id) == (55_000, 0)


def test_success_after_failure_is_flagged_and_moves_no_money(
    split_api,  # noqa: F811
    pg_session_factory,
    caplog,
):
    _client, user, _headers, _settings = split_api
    _run_payout(split_api, pg_session_factory, "late-success")
    with pg_session_factory() as session:
        transfer = session.scalar(
            select(BeneficiaryTransfer).where(BeneficiaryTransfer.user_id == user.id)
        )
    provider = SimulatedPaymentAdapter({transfer.reference: "failed"})
    run_once(pg_session_factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)
    assert _money(pg_session_factory, user.id) == (75_000, 0)

    def _ledger_count() -> int:
        with pg_session_factory() as session:
            return session.scalar(select(func.count()).select_from(LedgerTransaction))

    postings = _ledger_count()
    event = TransferOutcomeEvent(
        provider="simulator",
        event_key="success-after-failure",
        event_type="transfer.success",
        reference=transfer.reference,
        outcome="success",
        provider_transfer_id=f"sim_{transfer.reference}",
    )
    for expected in ("processed", "duplicate"):
        with pg_session_factory() as session:
            assert ingest_transfer_outcome(session, event=event) == expected
            session.commit()

    assert _ledger_count() == postings
    assert _money(pg_session_factory, user.id) == (75_000, 0)
    assert "Provider reports success for failed transfer" in caplog.text
    with pg_session_factory() as session:
        assert session.get(BeneficiaryTransfer, transfer.id).status == "failed"
        (entry,) = session.scalars(
            select(AuditLog).where(
                AuditLog.action == "transfer.success_after_failure",
                AuditLog.target_id == str(transfer.id),
            )
        ).all()
        assert entry.metadata_json["amount_kobo"] == 20_000
