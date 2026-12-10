"""Test-only fake VerificationProvider adapter (E2-S2)."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.port import (
    BankInfo,
    PayInWebhookEvent,
    PaymentProviderError,
    ProviderRecord,
    ResolvedAccountResult,
    SimulatedPayInEvent,
    VirtualAccountResult,
)
from paysplit.adapters.verification.port import (
    VerificationCodeResult,
    VerificationLivenessResult,
    VerificationStartResult,
    VerificationStatusResult,
    VerificationWebhookEvent,
)
from paysplit.core.kyc_types import KycStatus, StepStatus, derive_overall_status


class FakeVerificationAdapter:
    """Deterministic in-memory VerificationProvider for unit and integration tests."""

    provider_name: str = "didit"

    def __init__(
        self,
        *,
        webhook_secret: str = "test-didit-webhook-secret",
        require_code: bool = False,
        valid_code: str = "123456",
    ) -> None:
        self.webhook_secret = webhook_secret
        self.require_code = require_code
        self.valid_code = valid_code
        self.calls: list[str] = []

    def start_kyc(
        self,
        *,
        user_id: str,
        id_type: str,
        identifier: str,
        first_name: str,
        last_name: str,
        phone: str | None = None,
        selfie_image: str | None = None,
    ) -> VerificationStartResult:
        self.calls.append("start_kyc")
        ref = f"fake_ref_{uuid.uuid4().hex[:10]}"
        identity_status = (
            StepStatus.ACTION_REQUIRED.value if self.require_code else StepStatus.PASSED.value
        )
        liveness_status = StepStatus.NOT_STARTED.value
        return VerificationStartResult(
            provider=self.provider_name,
            provider_reference=ref,
            identity_status=identity_status,
            liveness_status=liveness_status,
            overall_status=derive_overall_status(identity_status, liveness_status),
            requires_code=self.require_code,
            raw_status="otp_required" if self.require_code else "verified",
        )

    def submit_code(
        self,
        *,
        provider_reference: str,
        code: str,
    ) -> VerificationCodeResult:
        self.calls.append("submit_code")
        verified = code == self.valid_code
        identity_status = StepStatus.PASSED.value if verified else StepStatus.ACTION_REQUIRED.value
        return VerificationCodeResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            identity_status=identity_status,
            overall_status=derive_overall_status(identity_status, StepStatus.NOT_STARTED.value),
            verified=verified,
            failure_reason=None if verified else "Invalid or expired verification code.",
            raw_status="verified" if verified else "otp_failed",
        )

    def start_liveness(
        self,
        *,
        provider_reference: str,
        selfie_image: str,
    ) -> VerificationLivenessResult:
        self.calls.append("start_liveness")
        return VerificationLivenessResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            liveness_status=StepStatus.PENDING_REVIEW.value,
            overall_status=KycStatus.PENDING_REVIEW,
            raw_status="pending_review",
        )

    def get_status(
        self,
        *,
        provider_reference: str,
    ) -> VerificationStatusResult:
        self.calls.append("get_status")
        return VerificationStatusResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            identity_status=StepStatus.PASSED.value,
            liveness_status=StepStatus.PENDING_REVIEW.value,
            overall_status=KycStatus.PENDING_REVIEW,
            raw_status="pending_review",
        )

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str | None,
    ) -> bool:
        if not signature:
            return False
        provided = signature.strip()
        if provided.lower().startswith("sha256="):
            provided = provided[7:]
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected.lower(), provided.lower())

    def parse_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> VerificationWebhookEvent:
        raw_status = str(payload.get("status") or "pending_review").lower()
        user_reference = str(payload.get("vendor_data") or "") or None
        provider_ref = str(payload.get("reference_id") or "")
        event_key = str(payload.get("event_id") or f"evt_{provider_ref}_{raw_status}")
        if raw_status == "approved":
            return VerificationWebhookEvent(
                provider=self.provider_name,
                event_key=event_key,
                event_type=str(payload.get("event") or "kyc.approved"),
                provider_reference=provider_ref,
                user_reference=user_reference,
                identity_status=StepStatus.PASSED.value,
                liveness_status=StepStatus.PASSED.value,
                overall_status=KycStatus.APPROVED,
                raw_status=raw_status,
            )
        if raw_status in {"rejected", "failed", "declined"}:
            return VerificationWebhookEvent(
                provider=self.provider_name,
                event_key=event_key,
                event_type=str(payload.get("event") or "kyc.rejected"),
                provider_reference=provider_ref,
                user_reference=user_reference,
                liveness_status=StepStatus.FAILED.value,
                overall_status=KycStatus.REJECTED,
                raw_status=raw_status,
                failure_reason=str(payload.get("failure_reason") or "Liveness failed."),
            )
        if raw_status in {"reverification_required", "expired"}:
            return VerificationWebhookEvent(
                provider=self.provider_name,
                event_key=event_key,
                event_type=str(payload.get("event") or "kyc.reverification_required"),
                provider_reference=provider_ref,
                user_reference=user_reference,
                overall_status=KycStatus.REVERIFICATION_REQUIRED,
                raw_status=raw_status,
                failure_reason=str(payload.get("failure_reason") or "Reverification required."),
            )
        return VerificationWebhookEvent(
            provider=self.provider_name,
            event_key=event_key,
            event_type=str(payload.get("event") or "kyc.pending_review"),
            provider_reference=provider_ref,
            user_reference=user_reference,
            liveness_status=StepStatus.PENDING_REVIEW.value,
            overall_status=KycStatus.PENDING_REVIEW,
            raw_status=raw_status,
        )


class FakePaymentProvider:
    """Deterministic in-memory PaymentProvider for unit and integration tests."""

    provider_name: str = "paystack"

    def __init__(
        self,
        *,
        webhook_secret: str = "test-paystack-webhook-secret",
        fail_on_create: bool = False,
        fail_on_banks: bool = False,
        fail_on_resolve: bool = False,
        invalid_accounts: set[str] | None = None,
        app_env: str = "test",
    ) -> None:
        self.webhook_secret = webhook_secret
        self.fail_on_create = fail_on_create
        self.fail_on_banks = fail_on_banks
        self.fail_on_resolve = fail_on_resolve
        self.invalid_accounts = invalid_accounts or {"0000000000"}
        self.calls: list[str] = []
        # The provider's own records, seeded by reconciliation tests.
        self.pay_in_records: list[ProviderRecord] = []
        self.transfer_records: list[ProviderRecord] = []
        self.list_error: PaymentProviderError | None = None
        # Simulated pay-ins need a test key; the transport keeps it from reaching Paystack.
        self._delegate = PaystackPaymentAdapter(
            secret_key="sk_test_fake",
            webhook_secret=webhook_secret,
            app_env=app_env,
            client=httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(401))),
        )

    def list_pay_ins(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        return self._listed("list_pay_ins", self.pay_in_records, since, until)

    def list_transfers(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        return self._listed("list_transfers", self.transfer_records, since, until)

    def _listed(
        self, call: str, records: list[ProviderRecord], since: datetime, until: datetime
    ) -> list[ProviderRecord]:
        self.calls.append(call)
        if self.list_error is not None:
            raise self.list_error
        return [r for r in records if r.occurred_at is None or since <= r.occurred_at <= until]

    def create_virtual_account(
        self,
        *,
        user_id: str,
        email: str,
        first_name: str,
        last_name: str,
        phone: str | None = None,
        account_reference: str | None = None,
        identity: tuple[str, str] | None = None,
    ) -> VirtualAccountResult:
        self.calls.append("create_virtual_account")
        if self.fail_on_create:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Simulated Paystack DVA failure.",
                status_code=502,
                retryable=True,
            )
        suffix = str(abs(hash(user_id)) % 10_000_000_000).zfill(10)
        return VirtualAccountResult(
            provider=self.provider_name,
            provider_customer_id=f"CUS_{uuid.uuid4().hex[:10]}",
            provider_account_id=f"DVA_{uuid.uuid4().hex[:10]}",
            account_number=suffix,
            bank_name="Wema Bank",
            account_name=f"{first_name} {last_name}".strip(),
            currency="NGN",
        )

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str | None,
    ) -> bool:
        return self._delegate.verify_webhook_signature(
            raw_body=raw_body,
            signature=signature,
        )

    def parse_pay_in_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> PayInWebhookEvent:
        return self._delegate.parse_pay_in_webhook(payload=payload)

    def simulate_pay_in(
        self,
        *,
        account_number: str,
        amount_kobo: int,
        currency: str = "NGN",
        reference: str | None = None,
    ) -> SimulatedPayInEvent:
        self.calls.append("simulate_pay_in")
        return self._delegate.simulate_pay_in(
            account_number=account_number,
            amount_kobo=amount_kobo,
            currency=currency,
            reference=reference,
        )

    def list_banks(
        self,
        *,
        country: str = "nigeria",
    ) -> list[BankInfo]:
        self.calls.append("list_banks")
        if self.fail_on_banks:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Simulated Paystack bank list outage.",
                status_code=502,
                retryable=True,
            )
        return [
            BankInfo(name="Access Bank", code="044", slug="access-bank", currency="NGN"),
            BankInfo(name="Guaranty Trust Bank", code="058", slug="gtbank", currency="NGN"),
            BankInfo(name="Wema Bank", code="035", slug="wema-bank", currency="NGN"),
        ]

    def resolve_account(
        self,
        *,
        account_number: str,
        bank_code: str,
    ) -> ResolvedAccountResult:
        self.calls.append("resolve_account")
        if self.fail_on_resolve:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Simulated Paystack resolve outage.",
                status_code=502,
                retryable=True,
            )
        if account_number in self.invalid_accounts or bank_code == "999":
            raise PaymentProviderError(
                code="INVALID_BANK_ACCOUNT",
                message="Could not resolve bank account details.",
                status_code=400,
                retryable=False,
            )
        return ResolvedAccountResult(
            account_number=account_number,
            account_name=f"VERIFIED HOLDER {account_number[-4:]}",
            bank_code=bank_code,
        )

    def build_raw_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> tuple[bytes, str]:
        raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        sig = hmac.new(
            self.webhook_secret.encode("utf-8"),
            raw_body,
            hashlib.sha512,
        ).hexdigest()
        return raw_body, sig

    @staticmethod
    def now_iso() -> str:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")
