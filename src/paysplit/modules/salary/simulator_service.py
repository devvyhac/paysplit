"""Register and deliver admin-created test salary pay-ins.

With the payment simulator the pay-in event is built here. With Paystack (test key, outside
production only) it is built, signed, verified and parsed by the Paystack adapter, as a webhook
would be. Both end in the same ingestion path as a real pay-in.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, aliased

from paysplit.adapters.payment.paystack import SIGNATURE_HEADER, SIMULATED_REFERENCE_PREFIX
from paysplit.adapters.payment.port import PayInWebhookEvent, PaymentProvider
from paysplit.adapters.payment.simulator import SIMULATOR_PROVIDER
from paysplit.common.errors import ConflictError, NotFoundError
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.salary.models import SalaryPayment, SimulatedPayIn
from paysplit.modules.webhooks.service import ingest_payment_event
from paysplit.worker import JOB_TYPE_SIMULATED_PAY_IN, enqueue_job


def eligible_customers_query(provider_name: str) -> Select[User, CollectionAccount]:
    latest = aliased(KycVerification)
    latest_id = (
        select(latest.id)
        .where(latest.user_id == User.id)
        .order_by(latest.created_at.desc(), latest.id.desc())
        .limit(1)
        .correlate(User)
        .scalar_subquery()
    )
    return (
        select(User, CollectionAccount)
        .join(CollectionAccount, CollectionAccount.user_id == User.id)
        .join(KycVerification, KycVerification.id == latest_id)
        .where(
            User.role == "user",
            User.status == "active",
            User.email_verified_at.is_not(None),
            KycVerification.overall_status == "approved",
            CollectionAccount.provider == provider_name,
            CollectionAccount.status == "active",
            CollectionAccount.currency == "NGN",
            CollectionAccount.account_number.is_not(None),
        )
    )


def eligible_customer(
    session: Session, customer_id: UUID, *, provider_name: str, lock: bool = False
) -> tuple[User, CollectionAccount] | None:
    if lock:
        # KYC enrollment also locks the user before inserting a new verification.
        session.execute(select(User.id).where(User.id == customer_id).with_for_update())
    query = eligible_customers_query(provider_name).where(User.id == customer_id)
    if lock:
        query = query.with_for_update(of=(CollectionAccount, KycVerification))
    row = session.execute(query).one_or_none()
    return (row[0], row[1]) if row is not None else None


def ineligible_customer() -> NotFoundError:
    return NotFoundError(
        code="SIMULATOR_CUSTOMER_NOT_FOUND",
        message="No eligible test salary account was found for this customer.",
    )


def get_request(session: Session, reference: str, *, lock: bool = False) -> SimulatedPayIn:
    pay_in = session.get(SimulatedPayIn, reference, with_for_update=lock)
    if pay_in is None:
        raise NotFoundError(code="SIMULATED_PAY_IN_NOT_FOUND", message="Unknown pay-in reference.")
    return pay_in


def register_pay_in(
    session: Session,
    *,
    admin_id: UUID,
    customer_id: UUID,
    amount_kobo: int,
    delay_seconds: int,
    idempotency_key: str,
    provider: PaymentProvider,
) -> tuple[SimulatedPayIn, bool]:
    # Serialize submissions by the same admin before checking for a matching key.
    session.execute(select(User.id).where(User.id == admin_id).with_for_update()).one()
    previous = session.scalar(
        select(SimulatedPayIn).where(
            SimulatedPayIn.admin_id == admin_id, SimulatedPayIn.idempotency_key == idempotency_key
        )
    )
    if previous is not None:
        if (previous.customer_id, previous.amount_kobo, previous.delay_seconds) != (
            customer_id,
            amount_kobo,
            delay_seconds,
        ):
            raise ConflictError(
                code="SIMULATOR_IDEMPOTENCY_CONFLICT",
                message="This idempotency key was already used with different inputs.",
            )
        return previous, True

    eligible = eligible_customer(
        session, customer_id, provider_name=provider.provider_name, lock=True
    )
    if eligible is None:
        raise ineligible_customer()
    _, account = eligible
    assert account.account_number is not None
    pay_in = SimulatedPayIn(
        reference=f"sim-{uuid4().hex}",
        admin_id=admin_id,
        idempotency_key=idempotency_key,
        customer_id=customer_id,
        collection_account_id=account.id,
        account_number=account.account_number,
        amount_kobo=amount_kobo,
        delay_seconds=delay_seconds,
        scheduled_at=datetime.now(UTC) + timedelta(seconds=delay_seconds),
        status="scheduled",
    )
    session.add(pay_in)
    audit_service.record(
        session,
        action="simulator.pay_in_registered",
        actor_user_id=admin_id,
        actor_role="admin",
        target_type="simulated_pay_in",
        target_id=pay_in.reference,
        metadata={
            "customer_id": str(customer_id),
            "amount_kobo": amount_kobo,
            "provider": provider.provider_name,
        },
    )
    if delay_seconds:
        enqueue_job(
            session,
            job_type=JOB_TYPE_SIMULATED_PAY_IN,
            idempotency_key=pay_in.reference,
            payload={"reference": pay_in.reference},
            run_at=pay_in.scheduled_at,
        )
    else:
        deliver_pay_in(session, pay_in, provider=provider)
    return pay_in, False


def payment_of(session: Session, pay_in: SimulatedPayIn) -> SalaryPayment | None:
    """The salary payment this request was credited as, under either provider."""
    references = (pay_in.reference, f"paystack:{SIMULATED_REFERENCE_PREFIX}{pay_in.reference}")
    return session.scalar(
        select(SalaryPayment).where(SalaryPayment.provider_reference.in_(references))
    )


def _pay_in_event(
    provider: PaymentProvider, pay_in: SimulatedPayIn, now: datetime
) -> PayInWebhookEvent:
    metadata = {"simulated": True, "source": "admin_test", "admin_id": str(pay_in.admin_id)}
    if provider.provider_name == SIMULATOR_PROVIDER:
        return PayInWebhookEvent(
            provider=SIMULATOR_PROVIDER,
            event_key=pay_in.reference,
            event_type="salary.pay_in",
            provider_reference=pay_in.reference,
            account_number=pay_in.account_number,
            amount_kobo=pay_in.amount_kobo,
            currency="NGN",
            paid_at=pay_in.credited_at or now,
            is_confirmed_pay_in=True,
            raw_metadata=metadata,
        )
    # Refused by the adapter unless it holds a test key outside production.
    signed = provider.simulate_pay_in(
        account_number=pay_in.account_number,
        amount_kobo=pay_in.amount_kobo,
        reference=pay_in.reference,
    )
    if not provider.verify_webhook_signature(
        raw_body=signed.raw_body, signature=signed.headers[SIGNATURE_HEADER]
    ):
        raise RuntimeError("Test pay-in event failed signature verification")
    event = provider.parse_pay_in_webhook(payload=json.loads(signed.raw_body))
    return replace(
        event,
        event_key=f"admin_test:{pay_in.reference}",
        raw_metadata={**event.raw_metadata, **metadata},
    )


def deliver_pay_in(session: Session, pay_in: SimulatedPayIn, *, provider: PaymentProvider) -> str:
    now = datetime.now(UTC)
    if pay_in.status == "failed" or now < pay_in.scheduled_at:
        return pay_in.status
    if pay_in.status == "scheduled":
        eligible = eligible_customer(
            session, pay_in.customer_id, provider_name=provider.provider_name, lock=True
        )
        if eligible is None or (
            eligible[1].id != pay_in.collection_account_id
            or eligible[1].account_number != pay_in.account_number
        ):
            pay_in.status = "failed"
            pay_in.failure_code = "SIMULATOR_CUSTOMER_INELIGIBLE"
            return "failed"
    else:
        # Another provider's event would not match the credit and would be filed as unmatched.
        account = session.get(CollectionAccount, pay_in.collection_account_id)
        if account is None or account.provider != provider.provider_name:
            raise ConflictError(
                code="SIMULATOR_PROVIDER_CHANGED",
                message="This pay-in was made under another payment provider.",
            )

    outcome = ingest_payment_event(session, event=_pay_in_event(provider, pay_in, now))
    if pay_in.status == "credited":
        if outcome != "duplicate":
            raise RuntimeError("Credited simulated request is missing its provider event")
    elif outcome == "credited":
        pay_in.status = "credited"
        pay_in.credited_at = now
    else:
        raise RuntimeError(f"Unexpected simulated payment result: {outcome}")
    return outcome
