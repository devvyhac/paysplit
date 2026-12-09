"""Shared transactional ingestion for authenticated and internal payment events."""

from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.adapters.payment.port import PayInWebhookEvent
from paysplit.common.logging import scrub_value
from paysplit.modules.salary.service import process_pay_in_webhook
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
