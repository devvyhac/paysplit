"""Shared transactional ingestion for authenticated and internal payment events."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import PayInWebhookEvent, TransferOutcomeEvent
from paysplit.common.logging import scrub_value
from paysplit.modules.salary.service import process_pay_in_webhook
from paysplit.modules.splits.models import BeneficiaryTransfer
from paysplit.modules.splits.transfers import apply_outcome
from paysplit.modules.webhooks.models import ProviderEvent


def ingest_payment_event(session: Session, *, event: PayInWebhookEvent) -> str:
    safe_payload = scrub_value(event.raw_metadata)
    provider_event = ProviderEvent(
        provider=event.provider,
        event_key=event.event_key,
        event_type=event.event_type,
        payload=safe_payload if isinstance(safe_payload, dict) else {},
        signature_valid=True,
        processed_at=datetime.now(UTC),
    )
    try:
        with session.begin_nested():
            session.add(provider_event)
            session.flush()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint != "uq_provider_events_provider_key":
            raise
        return "duplicate"

    return process_pay_in_webhook(session, event=event)


def ingest_transfer_outcome(session: Session, *, event: TransferOutcomeEvent) -> str:
    """Persist/dedupe a verified transfer outcome and use the shared applicator."""
    safe_payload = scrub_value(event.raw_metadata)
    provider_event = ProviderEvent(
        provider=event.provider,
        event_key=event.event_key,
        event_type=event.event_type,
        payload=safe_payload if isinstance(safe_payload, dict) else {},
        signature_valid=True,
        processed_at=datetime.now(UTC),
    )
    try:
        with session.begin_nested():
            session.add(provider_event)
            session.flush()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint != "uq_provider_events_provider_key":
            raise
        return "duplicate"
    known = session.scalar(
        select(BeneficiaryTransfer.id).where(BeneficiaryTransfer.reference == event.reference)
    )
    if known is None:
        # A webhook URL shared with other projects also delivers their transfers.
        return "ignored"
    apply_outcome(
        session,
        reference=event.reference,
        outcome=event.outcome,
        provider_transfer_id=event.provider_transfer_id,
        source_provider=event.provider,
        source_environment=event.environment,
        amount_kobo=event.amount_kobo,
        currency=event.currency,
        verified=True,
    )
    return "processed"
