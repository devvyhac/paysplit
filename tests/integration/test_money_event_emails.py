"""One email per money event: salary received, payout receipt, failed or reversed payout."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from tests.conftest import make_test_settings
from tests.fakes import FakePaymentProvider
from tests.integration.test_mock_transfers import _as_paystack_transfer, _run_with_beneficiary
from tests.integration.test_split_execution import split_api  # noqa: F401

from paysplit.adapters.email.port import EmailMessage, EmailSendResult
from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.port import TransferOutcomeEvent
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.modules.splits.models import BeneficiaryTransfer
from paysplit.modules.webhooks.service import ingest_transfer_outcome
from paysplit.worker import EmailLog, Job, run_once


class _Outbox:
    provider_name = "stub"

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> EmailSendResult:
        self.sent.append(message)
        return EmailSendResult(provider="stub", provider_message_id=f"msg-{len(self.sent)}")

    def subjects(self, prefix: str) -> list[str]:
        return [m.subject for m in self.sent if m.subject.startswith(prefix)]


def _work(session_factory, outbox, provider) -> None:
    run_once(session_factory, outbox, batch_size=20, transfer_provider=provider)


def _transfers(session_factory) -> list[BeneficiaryTransfer]:
    with session_factory() as session:
        return list(
            session.scalars(select(BeneficiaryTransfer).order_by(BeneficiaryTransfer.reserved_at))
        )


def _email_keys(session_factory) -> list[str]:
    with session_factory() as session:
        return sorted(
            session.scalars(select(Job.idempotency_key).where(Job.job_type == "send_email"))
        )


def _replay(session_factory, transfer, outcome: str, event_key: str) -> str:
    """Deliver a provider outcome event the way the transfer webhook does."""
    with session_factory() as session:
        result = ingest_transfer_outcome(
            session,
            event=TransferOutcomeEvent(
                provider="simulator",
                event_key=event_key,
                event_type=f"transfer.{outcome}",
                reference=transfer.reference,
                outcome=outcome,
                provider_transfer_id=transfer.provider_transfer_id,
            ),
        )
        session.commit()
        return result


def test_processing_is_silent_then_success_and_reversal_email_once(
    split_api,  # noqa: F811
    pg_session_factory,
):
    _run_with_beneficiary(split_api, pg_session_factory, "email-reversal")
    reference = _transfers(pg_session_factory)[0].reference
    provider = SimulatedPaymentAdapter({reference: "timeout"})
    outbox = _Outbox()

    _work(pg_session_factory, outbox, provider)
    assert _transfers(pg_session_factory)[0].status == "processing"
    assert [m.subject for m in outbox.sent] == ["Salary received: NGN 1,000.00"]

    with pg_session_factory() as session:
        verify = session.scalar(select(Job).where(Job.job_type == "verify_transfer"))
        verify.run_at = datetime.now(UTC)
        session.commit()
    _work(pg_session_factory, outbox, provider)
    _work(pg_session_factory, outbox, provider)
    transfer = _transfers(pg_session_factory)[0]
    assert transfer.status == "success"
    assert outbox.subjects("Payout") == ["Payout receipt: NGN 200.00"]
    receipt = outbox.sent[-1]
    assert "To: Rent" in receipt.text
    assert f"Reference: {reference}" in receipt.text
    assert "0123456789" not in receipt.text + receipt.html
    assert "test-mode" not in receipt.text

    assert _replay(pg_session_factory, transfer, "success", "ok-1") == "processed"
    assert _replay(pg_session_factory, transfer, "success", "ok-1") == "duplicate"
    assert _replay(pg_session_factory, transfer, "reversed", "rev-1") == "processed"
    assert _replay(pg_session_factory, transfer, "reversed", "rev-1") == "duplicate"
    assert _replay(pg_session_factory, transfer, "reversed", "rev-2") == "processed"
    _work(pg_session_factory, outbox, provider)

    assert outbox.subjects("Payout") == [
        "Payout receipt: NGN 200.00",
        "Payout reversed: NGN 200.00",
    ]
    assert len(outbox.sent) == 3
    with pg_session_factory() as session:
        assert sorted(session.scalars(select(EmailLog.template))) == [
            "payout_failed",
            "payout_receipt",
            "salary_received",
        ]


def test_failed_payout_emails_once_and_a_retry_gets_its_own_receipt(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    execution_id = _run_with_beneficiary(split_api, pg_session_factory, "email-failed")
    first = _transfers(pg_session_factory)[0]
    provider = SimulatedPaymentAdapter({first.reference: "failed"})
    outbox = _Outbox()

    _work(pg_session_factory, outbox, provider)
    failed = _transfers(pg_session_factory)[0]
    assert failed.status == "failed"
    assert outbox.subjects("Payout") == ["Payout failed: NGN 200.00"]
    assert _replay(pg_session_factory, failed, "failed", "fail-1") == "processed"
    assert _replay(pg_session_factory, failed, "failed", "fail-1") == "duplicate"
    _work(pg_session_factory, outbox, provider)
    assert outbox.subjects("Payout") == ["Payout failed: NGN 200.00"]

    retried = client.post(f"/api/v1/splits/{execution_id}/retry-failed", headers=headers)
    assert retried.status_code == 200, retried.text
    _work(pg_session_factory, outbox, provider)
    second = _transfers(pg_session_factory)[1]
    assert second.status == "success"
    assert outbox.subjects("Payout") == [
        "Payout failed: NGN 200.00",
        "Payout receipt: NGN 200.00",
    ]
    assert [k for k in _email_keys(pg_session_factory) if k.startswith("payout_")] == [
        f"payout_failed:{first.id}",
        f"payout_receipt:{second.id}",
    ]


@pytest.mark.parametrize("path", ["/api/v1/webhooks/transfers", "/api/v1/webhooks/payments"])
def test_replayed_transfer_webhook_enqueues_one_receipt(
    split_api,  # noqa: F811
    pg_session_factory,
    monkeypatch,
    path,
):
    client = split_api[0]
    _run_with_beneficiary(split_api, pg_session_factory, "email-webhook")
    reference = _as_paystack_transfer(
        pg_session_factory, status="processing", provider_environment="test"
    )
    secret = "test-paystack-webhook-secret"
    monkeypatch.setattr(
        client.app.state,
        "settings",
        make_test_settings(PAYMENT_PROVIDER="paystack", PAYOUT_FUNDING_MODE="verified_funds"),
    )
    monkeypatch.setattr(
        client.app.state,
        "payment_provider",
        PaystackPaymentAdapter(secret_key="", webhook_secret=secret, app_env="test"),
    )
    body, signature = FakePaymentProvider(webhook_secret=secret).build_raw_webhook(
        payload={
            "event": "transfer.success",
            "data": {"id": 91, "reference": reference, "amount": 20_000, "currency": "NGN"},
        }
    )

    for duplicate in (False, True):
        response = client.post(path, content=body, headers={"x-paystack-signature": signature})
        assert response.status_code == 200, response.text
        assert response.json()["duplicate"] is duplicate

    assert [k.split(":")[0] for k in _email_keys(pg_session_factory)] == [
        "payout_receipt",
        "salary_received",
    ]

    # A shared webhook URL also delivers other projects' transfers: acknowledge, change nothing.
    foreign, foreign_signature = FakePaymentProvider(webhook_secret=secret).build_raw_webhook(
        payload={
            "event": "transfer.success",
            "data": {"id": 92, "reference": "other-project", "amount": 5, "currency": "NGN"},
        }
    )
    response = client.post(
        path, content=foreign, headers={"x-paystack-signature": foreign_signature}
    )
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "ignored"

    # Both routes demand a valid signature and a verified-funds database.
    response = client.post(path, content=body, headers={"x-paystack-signature": "0" * 128})
    assert response.json()["error"]["code"] == "INVALID_WEBHOOK_SIGNATURE"
    client.app.state.settings = make_test_settings()  # already restored by monkeypatch
    response = client.post(path, content=body, headers={"x-paystack-signature": signature})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "TRANSFER_WEBHOOK_DISABLED"
