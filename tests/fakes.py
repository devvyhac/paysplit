"""Test-only fake VerificationProvider adapter (E2-S2)."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Any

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
        identity_status = (
            StepStatus.PASSED.value if verified else StepStatus.ACTION_REQUIRED.value
        )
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
        provider_ref = str(payload.get("reference_id") or "")
        event_key = str(payload.get("event_id") or f"evt_{provider_ref}_{raw_status}")
        if raw_status == "approved":
            return VerificationWebhookEvent(
                provider=self.provider_name,
                event_key=event_key,
                event_type=str(payload.get("event") or "kyc.approved"),
                provider_reference=provider_ref,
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
                overall_status=KycStatus.REVERIFICATION_REQUIRED,
                raw_status=raw_status,
                failure_reason=str(
                    payload.get("failure_reason") or "Reverification required."
                ),
            )
        return VerificationWebhookEvent(
            provider=self.provider_name,
            event_key=event_key,
            event_type=str(payload.get("event") or "kyc.pending_review"),
            provider_reference=provider_ref,
            liveness_status=StepStatus.PENDING_REVIEW.value,
            overall_status=KycStatus.PENDING_REVIEW,
            raw_status=raw_status,
        )
