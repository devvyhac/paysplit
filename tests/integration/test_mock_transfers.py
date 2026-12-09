"""Test-mode mock payouts: the ledger moves, Paystack is never called."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _StubEmailProvider
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.splits.models import BeneficiaryTransfer, FundingMode
from paysplit.modules.splits.transfers import apply_outcome
from paysplit.worker import Job, build_transfer_provider, run_once


def _run_with_beneficiary(split_api, pg_session_factory, reference: str):  # noqa: F811
    client, _user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, reference)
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
        headers=headers | {"Idempotency-Key": reference},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    return run.json()["execution"]["id"]


class _VerifiedFundsSession(Session):
    """Reports a verified_funds database; the real funding mode row cannot be changed."""

    def get(self, entity, ident, **kwargs):
        if entity is FundingMode:
            return FundingMode(id=1, mode="verified_funds")
        return super().get(entity, ident, **kwargs)


def _run_worker(session_factory, provider) -> None:
    factory = sessionmaker(**session_factory.kw, class_=_VerifiedFundsSession)
    run_once(factory, _StubEmailProvider(), batch_size=10, transfer_provider=provider)


def _mock_provider():
    """The worker's Paystack adapter with the mock on; any HTTP call fails the test."""
    settings = make_test_settings(
        PAYMENT_PROVIDER="paystack",
        PAYOUT_FUNDING_MODE="verified_funds",
        PAYSTACK_SECRET_KEY="sk_test_x",
        PAYSTACK_BASE_URL="http://127.0.0.1:9",
        PAYSTACK_MOCK_TRANSFERS=True,
    )
    provider = build_transfer_provider(settings)

    def _forbidden(*_args, **_kwargs):
        raise AssertionError("Paystack was called")

    provider._request = _forbidden
    return provider


def _as_paystack_transfer(session_factory, **changes) -> str:
    """Relabel the reserved transfer as a Paystack one, as verified_funds mode creates it."""
    with session_factory() as session:
        transfer = session.scalar(select(BeneficiaryTransfer))
        transfer.provider = "paystack"
        transfer.funding_provenance = "provider_verified"
        for name, value in changes.items():
            setattr(transfer, name, value)
        session.commit()
        return transfer.reference


def _state(session_factory):
    with session_factory() as session:
        transfer = session.scalar(select(BeneficiaryTransfer))
        account = session.scalar(select(CollectionAccount))
        salary = session.get(LedgerAccount, account.ledger_account_id).cached_balance
        return transfer, salary


@pytest.fixture(autouse=True)
def _worker_uses_test_key(split_api, monkeypatch):  # noqa: F811
    """The worker decrypts routing with the global settings; point them at the test key."""
    settings = split_api[3]
    monkeypatch.setattr("paysplit.common.config.get_settings", lambda: settings)


def test_mocked_payout_debits_once_and_replay_is_harmless(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, _settings = split_api
    execution_id = _run_with_beneficiary(split_api, pg_session_factory, "mock-success")
    reference = _as_paystack_transfer(pg_session_factory)
    provider = _mock_provider()

    _run_worker(pg_session_factory, provider)
    transfer, salary = _state(pg_session_factory)
    assert transfer.status == "success"
    assert transfer.provider_transfer_id == f"mock_{reference}"
    assert salary == 55_000  # 100k less the 25k wallet share and the 20k payout
    settlement = transfer.settlement_transaction_id
    assert settlement is not None
    done = client.get(f"/api/v1/splits/{execution_id}", headers=headers).json()
    assert done["execution"]["status"] == "successful"
    with pg_session_factory() as session:
        receipt = session.scalar(
            select(Job).where(Job.idempotency_key == f"payout_receipt:{transfer.id}")
        )
        assert "no money reached a bank account" in receipt.payload["text"]

    with pg_session_factory() as session:
        apply_outcome(
            session,
            reference=reference,
            outcome="success",
            provider_transfer_id=f"mock_{reference}",
            source_provider="paystack",
            source_environment=transfer.provider_environment,
            amount_kobo=20_000,
            currency="NGN",
        )
        session.commit()
    _run_worker(pg_session_factory, provider)
    transfer, salary = _state(pg_session_factory)
    assert (transfer.status, salary) == ("success", 55_000)
    assert transfer.settlement_transaction_id == settlement


def test_mocked_lookup_keeps_a_real_paystack_id(split_api, pg_session_factory):  # noqa: F811
    _run_with_beneficiary(split_api, pg_session_factory, "mock-in-flight")
    _as_paystack_transfer(pg_session_factory, status="processing", provider_transfer_id="77")

    _run_worker(pg_session_factory, _mock_provider())
    transfer, salary = _state(pg_session_factory)
    assert (transfer.status, transfer.provider_transfer_id, salary) == ("success", "77", 55_000)
