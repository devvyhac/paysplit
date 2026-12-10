"""GET /admin/reconciliation compares with the provider's records and corrects nothing (E11-S4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from tests.fakes import FakePaymentProvider
from tests.integration.test_mock_transfers import _as_paystack_transfer, _run_with_beneficiary
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import split_api  # noqa: F401

from paysplit.adapters.payment.port import PaymentProviderError, ProviderRecord
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import BeneficiaryTransfer
from paysplit.modules.splits.transfers import apply_outcome

URL = "/api/v1/admin/reconciliation"
EARLIER = datetime.now(UTC) - timedelta(hours=2)


@pytest.fixture(autouse=True)
def _global_settings_are_the_apps(split_api, monkeypatch):  # noqa: F811
    """A reserved transfer takes its environment and encryption key from the global settings."""
    settings = split_api[3]
    monkeypatch.setattr("paysplit.common.config.get_settings", lambda: settings)
    monkeypatch.setattr("paysplit.modules.splits.transfers.get_settings", lambda: settings)


@pytest.fixture()
def reconciliation(split_api, pg_session_factory):  # noqa: F811
    client, _user, _headers, settings = split_api
    admin = _create_user(pg_session_factory, email="auditor@example.com")
    with pg_session_factory() as session:
        stored = session.merge(admin)
        stored.role = "admin"
        session.commit()
        headers = _auth_headers(stored, settings.JWT_SECRET)
    provider = FakePaymentProvider()

    def report(**params):
        client.app.state.payment_provider = provider
        response = client.get(URL, headers=headers, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    return report, provider


def _pay_in(factory, reference: str, **values) -> None:
    fields = {
        "provider": "paystack",
        "provider_reference": f"paystack:{reference}",
        "account_number": "9912345678",
        "amount_kobo": 100_000,
        "currency": "NGN",
        "status": "credited",
        "funding_provenance": "provider_verified",
        "paid_at": EARLIER,
        "created_at": EARLIER,
    }
    with factory() as session:
        session.add(SalaryPayment(**(fields | values)))
        session.commit()


def _record(reference: str, amount_kobo: int = 100_000, status: str = "success", **values):
    return ProviderRecord(
        reference=reference,
        amount_kobo=amount_kobo,
        currency="NGN",
        status=status,
        occurred_at=values.pop("occurred_at", EARLIER),
        **values,
    )


def _kinds(issues) -> dict[str, str]:
    return {issue["reference"]: issue["kind"] for issue in issues}


def _money(factory):
    with factory() as session:
        return (
            session.scalar(select(func.count()).select_from(LedgerEntry)),
            sorted(session.scalars(select(LedgerAccount.cached_balance))),
            sorted(session.scalars(select(BeneficiaryTransfer.status))),
            session.scalar(select(func.count()).select_from(SalaryPayment)),
        )


def test_unmatched_and_orphan_pay_ins_are_reported(reconciliation, pg_session_factory):
    report, provider = reconciliation
    _pay_in(pg_session_factory, "matched")
    _pay_in(pg_session_factory, "wrong-amount")
    _pay_in(pg_session_factory, "only-ours")
    _pay_in(pg_session_factory, "no-account", status="unmatched", account_number="0000000001")
    _pay_in(pg_session_factory, "sim_admin-test", funding_provenance="simulated")
    _pay_in(pg_session_factory, "local-sim", provider="simulator", provider_reference="sim-1")
    provider.pay_in_records = [
        _record("matched"),
        _record("wrong-amount", 90_000),
        _record("no-account"),
        _record("only-theirs", account_number="9900000000"),
        # Its webhook may still be on the way.
        _record("just-paid", occurred_at=datetime.now(UTC)),
    ]
    before = _money(pg_session_factory)

    result = report()
    assert result["pay_in_check"] == {"status": "checked", "error_code": None}
    assert _kinds(result["pay_in_issues"]) == {
        "wrong-amount": "amount_mismatch",
        "only-ours": "missing_at_provider",
        "no-account": "no_salary_account",
        "only-theirs": "missing_locally",
    }
    orphan = next(i for i in result["pay_in_issues"] if i["reference"] == "only-theirs")
    assert (orphan["record_id"], orphan["provider_amount_kobo"]) == (None, 100_000)
    assert orphan["account_number_masked"].endswith("0000")
    assert "9900000000" not in str(result)
    assert (result["excluded"]["test_pay_ins"], result["excluded"]["simulator_records"]) == (1, 1)
    assert result["issue_count"] == 4
    assert _money(pg_session_factory) == before
    with pg_session_factory() as session:
        read = session.scalar(
            select(AuditLog).where(AuditLog.action == "admin.reconciliation_viewed")
        )
        assert read.metadata_json["issue_count"] == 4


@pytest.mark.parametrize(
    ("local", "remote", "expected"),
    [
        ("success", "success", None),
        ("success", "failed", "status_mismatch"),
        ("success", None, "missing_at_provider"),
        ("failed", "success", "status_mismatch"),
        ("failed", "reversed", None),
        ("failed", None, None),
        ("processing", "success", "status_mismatch"),
        ("processing", None, "missing_at_provider"),
        ("pending", None, None),
    ],
)
def test_transfer_states_are_compared(
    split_api,  # noqa: F811
    reconciliation,
    pg_session_factory,
    local,
    remote,
    expected,
):
    report, provider = reconciliation
    _run_with_beneficiary(split_api, pg_session_factory, "compare")
    reference = _as_paystack_transfer(
        pg_session_factory, status=local, created_at=EARLIER, updated_at=EARLIER
    )
    if remote:
        provider.transfer_records = [_record(reference, 20_000, remote)]
    before = _money(pg_session_factory)

    result = report()
    assert _kinds(result["transfer_issues"]) == ({reference: expected} if expected else {})
    assert _money(pg_session_factory) == before


def test_transfers_outside_the_provider_are_not_mismatches(
    split_api,  # noqa: F811
    reconciliation,
    pg_session_factory,
):
    report, provider = reconciliation
    _run_with_beneficiary(split_api, pg_session_factory, "excluded")

    # As the simulator reserves it.
    assert report()["transfer_issues"] == []

    reference = _as_paystack_transfer(
        pg_session_factory,
        status="success",
        provider_transfer_id="mock_x",
        created_at=EARLIER,
        updated_at=EARLIER,
    )
    result = report()
    assert result["transfer_issues"] == []
    assert result["excluded"]["mock_transfers"] == 1

    _as_paystack_transfer(
        pg_session_factory, provider_transfer_id=None, provider_environment="development"
    )
    provider.transfer_records = [
        _record(reference, 20_000),
        _record("ps_never-ours", 5_000),
        _record("another-project", 7_000),
    ]
    result = report()
    assert _kinds(result["transfer_issues"]) == {"ps_never-ours": "missing_locally"}
    assert result["excluded"]["other_environment_transfers"] == 1
    assert result["excluded"]["foreign_provider_transfers"] == 1


def test_ledger_mismatch_and_unreadable_provider(
    split_api,  # noqa: F811
    reconciliation,
    pg_session_factory,
):
    report, provider = reconciliation
    _run_with_beneficiary(split_api, pg_session_factory, "ledger")
    _as_paystack_transfer(
        pg_session_factory, status="success", created_at=EARLIER, updated_at=EARLIER
    )
    _pay_in(pg_session_factory, "no-account", status="unmatched")
    with pg_session_factory() as session:
        account = session.scalar(
            select(LedgerAccount).where(LedgerAccount.account_type == "salary")
        )
        account_id, balance = str(account.id), account.cached_balance
        session.execute(
            update(LedgerAccount)
            .where(LedgerAccount.id == account.id)
            .values(cached_balance=balance + 5)
        )
        session.commit()
    provider.list_error = PaymentProviderError(code="PAYMENT_PROVIDER_ERROR", message="down")

    result = report()
    assert result["ledger_mismatches"] == [
        {
            "account_id": account_id,
            "account_type": "salary",
            "cached_balance_kobo": balance + 5,
            "computed_balance_kobo": balance,
        }
    ]
    failed = {"status": "failed", "error_code": "PAYMENT_PROVIDER_ERROR"}
    assert (result["pay_in_check"], result["transfer_check"]) == (failed, failed)
    # Nothing is called missing when the provider could not be read.
    assert result["transfer_issues"] == []
    assert _kinds(result["pay_in_issues"]) == {"no-account": "no_salary_account"}


def test_simulator_has_nothing_to_compare_and_access_is_admin_only(
    split_api,  # noqa: F811
    reconciliation,
    pg_session_factory,
):
    client, _user, customer_headers, settings = split_api
    admin = _create_user(pg_session_factory, email="second@example.com")
    with pg_session_factory() as session:
        stored = session.merge(admin)
        stored.role = "admin"
        session.commit()
        headers = _auth_headers(stored, settings.JWT_SECRET)
    client.app.state.payment_provider = SimulatedPaymentAdapter()

    result = client.get(URL, headers=headers).json()
    assert result["pay_in_check"]["status"] == "not_applicable"
    assert result["transfer_check"]["status"] == "not_applicable"
    assert result["issue_count"] == 0

    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=customer_headers).status_code == 403
    for params in (
        {"from": "2026-02-01", "to": "2026-01-01"},
        {"from": "2025-01-01", "to": "2025-12-31"},
        {"to": "9999-12-31"},
    ):
        assert client.get(URL, headers=headers, params=params).status_code == 400, params


@pytest.mark.parametrize("outcome", ["success", "failed"])
def test_transfer_outcomes_are_audited_once(
    split_api,  # noqa: F811
    pg_session_factory,
    outcome,
):
    _run_with_beneficiary(split_api, pg_session_factory, "audited")
    reference = _as_paystack_transfer(pg_session_factory)

    # The second pass is a replay of the final outcome, as a repeated webhook would be.
    for step in ("processing", outcome, outcome):
        with pg_session_factory() as session:
            apply_outcome(
                session,
                reference=reference,
                outcome=step,
                amount_kobo=20_000,
                currency="NGN",
                verified=True,
            )
            session.commit()

    with pg_session_factory() as session:
        (entry,) = session.scalars(select(AuditLog).where(AuditLog.action.like("transfer.%")))
        transfer = session.scalar(select(BeneficiaryTransfer))
        assert entry.action == f"transfer.{outcome}"
        assert entry.target_id == str(transfer.id)
        assert entry.metadata_json["previous_status"] == "processing"
        assert entry.metadata_json["amount_kobo"] == 20_000
