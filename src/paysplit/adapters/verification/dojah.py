"""Dojah sandbox VerificationProvider adapter using sync httpx + raw-body HMAC (AD-2, INV-13)."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Any

import httpx

from paysplit.adapters.verification.port import (
    VerificationCodeResult,
    VerificationError,
    VerificationLivenessResult,
    VerificationStartResult,
    VerificationStatusResult,
    VerificationWebhookEvent,
)
from paysplit.common.logging import get_logger
from paysplit.core.kyc_types import KycStatus, StepStatus, derive_overall_status

logger = get_logger(__name__)


class DojahVerificationAdapter:
    """Nigeria BVN/NIN + liveness adapter backed by Dojah sandbox REST API."""

    provider_name: str = "dojah"

    def __init__(
        self,
        *,
        app_id: str,
        api_key: str,
        webhook_secret: str,
        base_url: str = "https://sandbox.dojah.io",
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._app_id = app_id
        self._api_key = api_key
        self._webhook_secret = webhook_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._client = client

    def _headers(self) -> dict[str, str]:
        if not self._app_id or not self._api_key:
            raise VerificationError(
                code="KYC_PROVIDER_NOT_CONFIGURED",
                message="Dojah sandbox credentials are not configured.",
                status_code=503,
            )
        return {
            "AppId": self._app_id,
            "Authorization": self._api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        headers = self._headers()
        try:
            if self._client is not None:
                resp = self._client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    timeout=self._timeout,
                )
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.request(
                        method,
                        url,
                        headers=headers,
                        params=params,
                        json=json_body,
                    )
        except httpx.TimeoutException as exc:
            logger.warning("Dojah request timed out for %s %s", method, path)
            raise VerificationError(
                code="KYC_PROVIDER_TIMEOUT",
                message="Identity verification provider timed out. Please try again.",
                status_code=504,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("Dojah transport error for %s %s: %s", method, path, type(exc).__name__)
            raise VerificationError(
                code="KYC_PROVIDER_UNAVAILABLE",
                message="Identity verification provider is temporarily unavailable.",
                status_code=503,
                retryable=True,
            ) from exc

        if resp.status_code >= 500:
            raise VerificationError(
                code="KYC_PROVIDER_UNAVAILABLE",
                message="Identity verification provider returned a server error.",
                status_code=503,
                retryable=True,
            )
        if resp.status_code == 400 or resp.status_code == 404 or resp.status_code == 422:
            raise VerificationError(
                code="KYC_VERIFICATION_FAILED",
                message="Identity verification could not be completed with the supplied details.",
                status_code=400,
                retryable=False,
            )
        if resp.status_code >= 400:
            raise VerificationError(
                code="KYC_PROVIDER_ERROR",
                message="Identity verification provider rejected the request.",
                status_code=502,
                retryable=False,
            )

        data = resp.json()
        return data if isinstance(data, dict) else {}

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
        """Submit BVN or NIN lookup to Dojah without logging raw PII."""
        normalized_type = id_type.lower()
        if normalized_type == "bvn":
            data = self._request("GET", "/api/v1/kyc/bvn/full", params={"bvn": identifier})
        elif normalized_type == "nin":
            data = self._request("GET", "/api/v1/kyc/nin", params={"nin": identifier})
        else:
            raise VerificationError(
                code="UNSUPPORTED_ID_TYPE",
                message=f"Unsupported identity type '{id_type}'.",
                status_code=422,
            )

        entity = data.get("entity") if isinstance(data.get("entity"), dict) else data
        provider_ref = str(
            entity.get("reference_id")
            or data.get("reference_id")
            or f"dojah_{user_id}_{uuid.uuid4().hex[:12]}"
        )
        requires_code = bool(entity.get("otp_required") or entity.get("requires_code"))
        raw_status = str(entity.get("status") or ("otp_required" if requires_code else "verified"))
        failure_reason: str | None = None

        if entity.get("valid") is False or raw_status.lower() in {
            "failed",
            "rejected",
            "invalid",
            "error",
        }:
            identity_status = StepStatus.FAILED.value
            failure_reason = str(
                entity.get("message")
                or entity.get("failure_reason")
                or "Identity verification failed."
            )
        elif requires_code:
            identity_status = StepStatus.ACTION_REQUIRED.value
        else:
            identity_status = StepStatus.PASSED.value

        liveness_status = StepStatus.NOT_STARTED.value
        overall = derive_overall_status(identity_status, liveness_status)
        return VerificationStartResult(
            provider=self.provider_name,
            provider_reference=provider_ref,
            identity_status=identity_status,
            liveness_status=liveness_status,
            overall_status=overall,
            requires_code=requires_code,
            failure_reason=failure_reason,
            raw_status=raw_status,
        )

    def submit_code(
        self,
        *,
        provider_reference: str,
        code: str,
    ) -> VerificationCodeResult:
        """Validate OTP/challenge code with Dojah."""
        try:
            data = self._request(
                "POST",
                "/api/v1/kyc/otp/validate",
                json_body={"reference_id": provider_reference, "code": code},
            )
        except VerificationError as exc:
            if exc.code == "KYC_VERIFICATION_FAILED":
                return VerificationCodeResult(
                    provider=self.provider_name,
                    provider_reference=provider_reference,
                    identity_status=StepStatus.ACTION_REQUIRED.value,
                    overall_status=KycStatus.ACTION_REQUIRED,
                    verified=False,
                    failure_reason="Invalid or expired verification code.",
                    raw_status="otp_failed",
                )
            raise

        entity = data.get("entity") if isinstance(data.get("entity"), dict) else data
        verified = bool(entity.get("valid", True))
        identity_status = (
            StepStatus.PASSED.value if verified else StepStatus.ACTION_REQUIRED.value
        )
        overall = derive_overall_status(identity_status, StepStatus.NOT_STARTED.value)
        return VerificationCodeResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            identity_status=identity_status,
            overall_status=overall,
            verified=verified,
            failure_reason=None if verified else "Invalid or expired verification code.",
            raw_status=str(entity.get("status") or ("verified" if verified else "otp_failed")),
        )

    def start_liveness(
        self,
        *,
        provider_reference: str,
        selfie_image: str,
    ) -> VerificationLivenessResult:
        """Submit selfie/liveness check to Dojah; keeps status pending until confirmed."""
        data = self._request(
            "POST",
            "/api/v1/ml/liveness",
            json_body={"reference_id": provider_reference, "image": selfie_image},
        )
        entity = data.get("entity") if isinstance(data.get("entity"), dict) else data
        raw_status = str(entity.get("status") or "pending_review").lower()
        liveness_status = StepStatus.PENDING_REVIEW.value
        overall = derive_overall_status(StepStatus.PASSED.value, liveness_status)
        return VerificationLivenessResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            liveness_status=liveness_status,
            overall_status=overall,
            raw_status=raw_status,
        )

    def get_status(
        self,
        *,
        provider_reference: str,
    ) -> VerificationStatusResult:
        """Query verification status from Dojah."""
        data = self._request(
            "GET",
            "/api/v1/kyc/verification",
            params={"reference_id": provider_reference},
        )
        entity = data.get("entity") if isinstance(data.get("entity"), dict) else data
        raw_status = str(entity.get("status") or "pending_review").lower()
        identity_status = str(entity.get("identity_status") or StepStatus.PASSED.value)
        liveness_status = str(entity.get("liveness_status") or StepStatus.PENDING_REVIEW.value)
        overall = derive_overall_status(identity_status, liveness_status)
        return VerificationStatusResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            identity_status=identity_status,
            liveness_status=liveness_status,
            overall_status=overall,
            raw_status=raw_status,
        )

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str | None,
    ) -> bool:
        """Verify HMAC-SHA256 signature on raw webhook body (INV-14)."""
        if not self._webhook_secret or not signature:
            return False
        provided = signature.strip()
        if provided.lower().startswith("sha256="):
            provided = provided[7:]
        expected = hmac.new(
            self._webhook_secret.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected.lower(), provided.lower())

    def parse_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> VerificationWebhookEvent:
        """Map a verified Dojah webhook payload into a normalized event."""
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        provider_reference = str(
            data.get("reference_id")
            or payload.get("reference_id")
            or data.get("verification_id")
            or ""
        )
        event_type = str(payload.get("event") or payload.get("type") or "kyc.updated")
        raw_status = str(
            data.get("status")
            or payload.get("status")
            or data.get("verification_status")
            or "pending_review"
        ).lower()
        event_key = str(
            payload.get("event_id")
            or payload.get("id")
            or hashlib.sha256(
                f"{provider_reference}:{event_type}:{raw_status}".encode()
            ).hexdigest()
        )

        identity_status: str | None = None
        liveness_status: str | None = None
        overall_status: KycStatus | None = None
        failure_reason: str | None = (
            str(data.get("failure_reason")) if data.get("failure_reason") else None
        )

        if raw_status in {"approved", "verified", "success", "completed"}:
            identity_status = (
                str(data["identity_status"]).lower() if data.get("identity_status") else None
            )
            liveness_status = StepStatus.PASSED.value
            overall_status = KycStatus.APPROVED
        elif raw_status in {"rejected", "failed", "declined"}:
            liveness_status = StepStatus.FAILED.value
            overall_status = KycStatus.REJECTED
            failure_reason = failure_reason or "Verification was rejected by provider."
        elif raw_status in {"reverification_required", "expired"}:
            overall_status = KycStatus.REVERIFICATION_REQUIRED
        elif raw_status in {"action_required", "otp_required"}:
            identity_status = StepStatus.ACTION_REQUIRED.value
            overall_status = KycStatus.ACTION_REQUIRED
        else:
            liveness_status = StepStatus.PENDING_REVIEW.value
            overall_status = KycStatus.PENDING_REVIEW

        return VerificationWebhookEvent(
            provider=self.provider_name,
            event_key=event_key,
            event_type=event_type,
            provider_reference=provider_reference,
            identity_status=identity_status,
            liveness_status=liveness_status,
            overall_status=overall_status,
            raw_status=raw_status,
            failure_reason=failure_reason,
        )
