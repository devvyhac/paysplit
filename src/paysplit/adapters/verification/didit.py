"""Didit sandbox VerificationProvider adapter using sync httpx + HMAC (AD-2, INV-13)."""

from __future__ import annotations

import hashlib
import hmac
import json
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

_VERIFIED_STATUSES = {"approved", "verified", "passed", "completed", "success"}
_FAILED_STATUSES = {"declined", "rejected", "failed", "invalid", "error"}


def _normalize_didit_status(raw_status: str) -> str:
    """Map Didit status strings to normalized 'verified', 'failed', or 'pending'."""
    lowered = raw_status.strip().lower()
    if lowered in _VERIFIED_STATUSES:
        return "verified"
    if lowered in _FAILED_STATUSES:
        return "failed"
    return "pending"


class DiditVerificationAdapter:
    """Nigeria BVN/NIN + passive liveness adapter backed by Didit verification REST API."""

    provider_name: str = "didit"

    def __init__(
        self,
        *,
        api_key: str,
        webhook_secret: str,
        base_url: str = "https://verification.didit.me",
        workflow_id: str = "",
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._webhook_secret = webhook_secret
        self._base_url = base_url.rstrip("/")
        self._workflow_id = workflow_id
        self._timeout = timeout_seconds
        self._client = client

    def _headers(self) -> dict[str, str]:
        if not self._api_key:
            raise VerificationError(
                code="KYC_PROVIDER_NOT_CONFIGURED",
                message="Didit sandbox credentials are not configured.",
                status_code=503,
            )
        return {
            "x-api-key": self._api_key,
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
            logger.warning("Didit request timed out for %s %s", method, path)
            raise VerificationError(
                code="KYC_PROVIDER_TIMEOUT",
                message="Identity verification provider timed out. Please try again.",
                status_code=504,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("Didit transport error for %s %s: %s", method, path, type(exc).__name__)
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
        if resp.status_code in {400, 404, 422}:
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

        try:
            data = resp.json()
        except ValueError as exc:
            raise VerificationError(
                code="KYC_PROVIDER_ERROR",
                message="Identity verification provider returned an invalid response.",
                status_code=502,
                retryable=True,
            ) from exc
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
        """Submit Nigerian BVN or NIN database validation to Didit without logging raw PII."""
        normalized_type = id_type.lower()
        payload: dict[str, Any] = {
            "issuing_state": "NGA",
            "vendor_data": user_id,
        }
        if normalized_type == "bvn":
            payload["nga_bank_verification_number"] = identifier
        elif normalized_type == "nin":
            payload["nga_national_id"] = identifier
        else:
            raise VerificationError(
                code="UNSUPPORTED_ID_TYPE",
                message=f"Unsupported identity type '{id_type}'.",
                status_code=422,
            )

        data = self._request("POST", "/v3/database-validation/", json_body=payload)
        db_val = (
            data.get("database_validation")
            if isinstance(data.get("database_validation"), dict)
            else data
        )
        provider_ref = str(
            data.get("session_id")
            or db_val.get("session_id")
            or db_val.get("reference_id")
            or data.get("reference_id")
            or f"didit_{user_id}_{uuid.uuid4().hex[:12]}"
        )
        raw_provider_status = str(
            db_val.get("status") or data.get("status") or "pending"
        )
        mapped = _normalize_didit_status(raw_provider_status)
        failure_reason: str | None = None

        if mapped == "failed" or db_val.get("valid") is False:
            identity_status = StepStatus.FAILED.value
            mapped = "failed"
            failure_reason = str(
                db_val.get("message")
                or db_val.get("failure_reason")
                or data.get("message")
                or "Identity verification failed."
            )
        elif mapped == "verified":
            identity_status = StepStatus.PASSED.value
        else:
            identity_status = StepStatus.PENDING.value

        liveness_status = StepStatus.NOT_STARTED.value
        overall = derive_overall_status(identity_status, liveness_status)
        return VerificationStartResult(
            provider=self.provider_name,
            provider_reference=provider_ref,
            identity_status=identity_status,
            liveness_status=liveness_status,
            overall_status=overall,
            requires_code=False,
            failure_reason=failure_reason,
            raw_status=mapped,
        )

    def submit_code(
        self,
        *,
        provider_reference: str,
        code: str,
    ) -> VerificationCodeResult:
        """Check provider status cleanly for flows that invoke challenge-code submission."""
        status_result = self.get_status(provider_reference=provider_reference)
        verified = status_result.identity_status == StepStatus.PASSED.value
        return VerificationCodeResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            identity_status=status_result.identity_status,
            overall_status=status_result.overall_status,
            verified=verified,
            failure_reason=None if verified else "Challenge code verification is not completed.",
            raw_status=status_result.raw_status,
        )

    def start_liveness(
        self,
        *,
        provider_reference: str,
        selfie_image: str,
    ) -> VerificationLivenessResult:
        """Submit passive liveness check to Didit without logging raw selfie/PII."""
        data = self._request(
            "POST",
            "/v3/liveness/",
            json_body={"session_id": provider_reference, "image": selfie_image},
        )
        liveness_obj = data.get("liveness") if isinstance(data.get("liveness"), dict) else data
        raw_provider_status = str(
            liveness_obj.get("status") or data.get("status") or "pending"
        )
        mapped = _normalize_didit_status(raw_provider_status)
        failure_reason: str | None = None

        if mapped == "verified":
            liveness_status = StepStatus.PASSED.value
        elif mapped == "failed":
            liveness_status = StepStatus.FAILED.value
            failure_reason = str(
                liveness_obj.get("message")
                or liveness_obj.get("failure_reason")
                or "Liveness verification failed."
            )
        else:
            liveness_status = StepStatus.PENDING_REVIEW.value

        overall = derive_overall_status(StepStatus.PASSED.value, liveness_status)
        return VerificationLivenessResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            liveness_status=liveness_status,
            overall_status=overall,
            failure_reason=failure_reason,
            raw_status=mapped,
        )

    def get_status(
        self,
        *,
        provider_reference: str,
    ) -> VerificationStatusResult:
        """Query verification session decision from Didit."""
        data = self._request("GET", f"/v3/session/{provider_reference}/decision/")
        decision = data.get("decision") if isinstance(data.get("decision"), dict) else data
        raw_provider_status = str(
            decision.get("status") or data.get("status") or "pending"
        )
        mapped = _normalize_didit_status(raw_provider_status)

        db_val = decision.get("database_validation")
        if isinstance(db_val, dict) and db_val.get("status"):
            id_mapped = _normalize_didit_status(str(db_val["status"]))
        else:
            id_mapped = mapped

        liveness_obj = decision.get("liveness")
        if isinstance(liveness_obj, dict) and liveness_obj.get("status"):
            live_mapped = _normalize_didit_status(str(liveness_obj["status"]))
        else:
            live_mapped = mapped

        identity_status = (
            StepStatus.PASSED.value
            if id_mapped == "verified"
            else StepStatus.FAILED.value
            if id_mapped == "failed"
            else StepStatus.PENDING.value
        )
        liveness_status = (
            StepStatus.PASSED.value
            if live_mapped == "verified"
            else StepStatus.FAILED.value
            if live_mapped == "failed"
            else StepStatus.PENDING_REVIEW.value
        )
        overall = derive_overall_status(identity_status, liveness_status)
        return VerificationStatusResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            identity_status=identity_status,
            liveness_status=liveness_status,
            overall_status=overall,
            raw_status=mapped,
        )

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str | None,
    ) -> bool:
        """Verify HMAC-SHA256 signature on raw body or canonical JSON (X-Signature-V2)."""
        if not self._webhook_secret or not signature:
            return False
        provided = signature.strip()
        if provided.lower().startswith("sha256="):
            provided = provided[7:]

        secret_bytes = self._webhook_secret.encode("utf-8")
        expected_raw = hmac.new(secret_bytes, raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected_raw.lower(), provided.lower()):
            return True

        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        if not isinstance(parsed, dict):
            return False

        canonical_bytes = json.dumps(
            parsed,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        expected_v2 = hmac.new(secret_bytes, canonical_bytes, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected_v2.lower(), provided.lower())

    def parse_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> VerificationWebhookEvent:
        """Map a verified Didit webhook payload into a normalized event."""
        decision = payload.get("decision") if isinstance(payload.get("decision"), dict) else None
        data = (
            decision
            if decision is not None
            else (payload.get("data") if isinstance(payload.get("data"), dict) else payload)
        )
        provider_reference = str(
            payload.get("session_id")
            or data.get("session_id")
            or data.get("reference_id")
            or payload.get("reference_id")
            or payload.get("verification_id")
            or ""
        )
        event_type = str(
            payload.get("webhook_type")
            or payload.get("event")
            or payload.get("type")
            or "status.updated"
        )
        raw_status = str(
            payload.get("status")
            or data.get("status")
            or data.get("verification_status")
            or "pending"
        ).lower()
        event_key = str(
            payload.get("event_id")
            or payload.get("webhook_id")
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

        if raw_status in _VERIFIED_STATUSES:
            identity_status = (
                str(data["identity_status"]).lower() if data.get("identity_status") else None
            )
            liveness_status = StepStatus.PASSED.value
            overall_status = KycStatus.APPROVED
        elif raw_status in _FAILED_STATUSES:
            liveness_status = StepStatus.FAILED.value
            overall_status = KycStatus.REJECTED
            failure_reason = failure_reason or "Verification was declined by provider."
        elif raw_status in {"reverification_required", "expired", "abandoned"}:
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
