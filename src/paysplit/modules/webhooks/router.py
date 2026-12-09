"""Inbound provider webhook endpoints (E01-REQ-06, AD-4, INV-14)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from paysplit.adapters.payment.port import PaymentProvider, PaymentProviderError
from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.db import get_db
from paysplit.common.errors import BadRequestError, ServiceUnavailableError, UnauthorizedError
from paysplit.common.logging import get_logger, scrub_value
from paysplit.modules.auth.dependencies import public_route
from paysplit.modules.kyc import service as kyc_service
from paysplit.modules.webhooks.models import ProviderEvent
from paysplit.modules.webhooks.service import ingest_payment_event, ingest_transfer_outcome

logger = get_logger(__name__)

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


@router.post("/kyc", dependencies=[Depends(public_route)])
async def receive_kyc_webhook(
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Verify raw-body HMAC signature, deduplicate via provider_events, and update KYC state."""
    raw_body = await request.body()
    signature = (
        request.headers.get("X-Signature-V2")
        or request.headers.get("X-Signature")
        or request.headers.get("X-Didit-Signature")
        or request.headers.get("X-Webhook-Signature")
    )

    verification_router: VerificationRouter = request.app.state.verification_router
    provider = verification_router.get_provider_by_name("didit")
    if provider is None:
        raise ServiceUnavailableError(
            code="KYC_PROVIDER_UNAVAILABLE",
            message="KYC verification provider is not configured.",
        )

    if not provider.verify_webhook_signature(raw_body=raw_body, signature=signature):
        logger.warning("Rejected KYC webhook with invalid HMAC signature")
        raise UnauthorizedError(
            code="INVALID_WEBHOOK_SIGNATURE",
            message="Invalid webhook signature.",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequestError(
            code="INVALID_WEBHOOK_PAYLOAD",
            message="Webhook body must be valid JSON.",
        ) from exc

    if not isinstance(payload, dict):
        raise BadRequestError(
            code="INVALID_WEBHOOK_PAYLOAD",
            message="Webhook JSON payload must be an object.",
        )

    event = provider.parse_webhook(payload=payload)
    safe_payload = scrub_value(payload)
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
    except IntegrityError:
        session.rollback()
        return {"status": "ok", "duplicate": True}

    kyc_service.apply_webhook_event(session, event=event)
    session.commit()
    return {"status": "ok", "duplicate": False}


@router.post("/payments", dependencies=[Depends(public_route)])
async def receive_payment_webhook(
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Authenticate Paystack callbacks, verify transactions, and process salary pay-in."""
    raw_body = await request.body()
    signature = request.headers.get("x-paystack-signature")

    payment_provider: PaymentProvider | None = getattr(request.app.state, "payment_provider", None)
    if payment_provider is None:
        raise ServiceUnavailableError(
            code="PAYMENT_PROVIDER_UNAVAILABLE",
            message="Payment provider is not configured.",
        )

    if not payment_provider.verify_webhook_signature(raw_body=raw_body, signature=signature):
        logger.warning("Rejected payment webhook with invalid signature")
        raise UnauthorizedError(
            code="INVALID_WEBHOOK_SIGNATURE",
            message="Invalid webhook signature.",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequestError(
            code="INVALID_WEBHOOK_PAYLOAD",
            message="Webhook body must be valid JSON.",
        ) from exc

    if not isinstance(payload, dict):
        raise BadRequestError(
            code="INVALID_WEBHOOK_PAYLOAD",
            message="Webhook JSON payload must be an object.",
        )

    try:
        event = await run_in_threadpool(payment_provider.parse_pay_in_webhook, payload=payload)
    except PaymentProviderError as exc:
        if exc.status_code >= 500:
            raise ServiceUnavailableError(code=exc.code, message=exc.message) from exc
        raise BadRequestError(code=exc.code, message=exc.message) from exc

    # A funding database consumes only its own provenance class. Simulator funding
    # never shares a payout queue with provider-verified salary credits.
    simulated = event.provider == "simulator" or (
        event.provider == "paystack" and event.provider_reference.startswith("paystack:sim_")
    )
    expected_mode = request.app.state.settings.PAYOUT_FUNDING_MODE
    if (expected_mode == "simulator") != simulated:
        raise UnauthorizedError(
            code="FUNDING_MODE_MISMATCH",
            message="Pay-in provenance does not match this funding database.",
        )

    outcome = ingest_payment_event(session, event=event)
    session.commit()
    if outcome == "duplicate":
        return {"status": "ok", "duplicate": True}
    return {"status": "ok", "duplicate": False, "outcome": outcome}


@router.post("/transfers", dependencies=[Depends(public_route)])
async def receive_transfer_webhook(
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Authenticate provider transfer evidence and apply it through shared settlement logic."""
    settings = request.app.state.settings
    if settings.PAYOUT_FUNDING_MODE != "verified_funds":
        raise UnauthorizedError(
            code="TRANSFER_WEBHOOK_DISABLED",
            message="Transfer callbacks are disabled for simulator funding databases.",
        )
    raw_body = await request.body()
    provider: PaymentProvider | None = getattr(request.app.state, "payment_provider", None)
    if provider is None or not hasattr(provider, "parse_transfer_webhook"):
        raise ServiceUnavailableError(
            code="PAYMENT_PROVIDER_UNAVAILABLE",
            message="Transfer callback provider is not configured.",
        )
    if not provider.verify_webhook_signature(
        raw_body=raw_body, signature=request.headers.get("x-paystack-signature")
    ):
        raise UnauthorizedError(
            code="INVALID_WEBHOOK_SIGNATURE", message="Invalid webhook signature."
        )
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequestError(
            code="INVALID_WEBHOOK_PAYLOAD", message="Webhook body must be valid JSON."
        ) from exc
    if not isinstance(payload, dict):
        raise BadRequestError(
            code="INVALID_WEBHOOK_PAYLOAD", message="Webhook JSON payload must be an object."
        )
    try:
        event = provider.parse_transfer_webhook(payload=payload)
    except PaymentProviderError as exc:
        if exc.status_code >= 500:
            raise ServiceUnavailableError(code=exc.code, message=exc.message) from exc
        raise BadRequestError(code=exc.code, message=exc.message) from exc
    outcome = ingest_transfer_outcome(session, event=event)
    session.commit()
    return {"status": "ok", "duplicate": outcome == "duplicate", "outcome": outcome}
