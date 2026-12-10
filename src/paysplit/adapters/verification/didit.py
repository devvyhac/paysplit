"""Didit sandbox VerificationProvider adapter using sync httpx + HMAC (AD-2, INV-13)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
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

# Session statuses are case-sensitive in Didit's documentation; webhooks are compared lower-cased:
# https://docs.didit.me/integration/verification-statuses
# "Resubmitted": a reviewer asks for steps to be redone. "Expired" and "Abandoned": the session
# ended unfinished. "Kyc Expired": a previously approved document passed its expiry date.
_ACTION_REQUIRED_REASONS = {
    "resubmitted": "Part of your identity check must be redone. Start verification again.",
    "expired": "Your identity check expired before you finished it. Start verification again.",
    "abandoned": "Your identity check was not finished. Start verification again.",
}

# Both services face-match the selfie against the enrolment photo held on the identity record:
# https://docs.didit.me/api-reference/database-validation/nigeria/bank-verification-number
# https://docs.didit.me/api-reference/database-validation/nigeria/national-id-facial
_IDENTITY_SERVICES = {
    "bvn": ("nga_bank_verification_number", "bvn"),
    "nin": ("nga_national_id_facial", "national_id"),
}
# Didit's documented selfie limit for database validation.
_MAX_SELFIE_BYTES = 2_000_000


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
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        files: dict[str, Any] | None = None,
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
                    files=files,
                    timeout=self._timeout,
                )
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.request(
                        method,
                        url,
                        headers=headers,
                        params=params,
                        files=files,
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
        selfie_image: str | None = None,
    ) -> VerificationStartResult:
        """Check a BVN or NIN, the owner's name and a selfie with Didit, without logging PII.

        The identity passes only when the registry matches the selfie against its enrolment photo
        and confirms the name. Passive liveness then runs on that same selfie, which ties the live
        person to the identity photo. If the liveness call fails, the whole check fails: a later
        selfie would not have been matched to the identity.
        """
        if id_type.lower() not in _IDENTITY_SERVICES:
            raise VerificationError(
                code="UNSUPPORTED_ID_TYPE",
                message="Unsupported identity type.",
                status_code=422,
            )
        service, identifier_field = _IDENTITY_SERVICES[id_type.lower()]
        fields: dict[str, Any] = {
            "issuing_state": (None, "NGA"),
            "services": (None, service),
            identifier_field: (None, identifier),
            "first_name": (None, first_name),
            "last_name": (None, last_name),
            "selfie": self._selfie_part(selfie_image),
            "vendor_data": (None, user_id),
            "save_api_request": (None, "false"),
        }
        data = self._request("POST", "/v3/database-validation/", files=fields)
        result = data.get("database_validation")
        if not isinstance(result, dict):
            raise VerificationError(code="KYC_PROVIDER_ERROR", message="Invalid provider result.")
        # With save_api_request=false, `validations` is one flat map of field results.
        validations = result.get("validations")
        fields_match = isinstance(validations, dict) and all(
            validations.get(field) == "full_match"
            for field in ("identification_number", "full_name")
        )
        status = result.get("status")
        match = result.get("match_type")
        failure_reason = None
        liveness_status = StepStatus.NOT_STARTED.value
        if status == "Declined" or match == "no_match":
            identity_status = StepStatus.FAILED.value
            failure_reason = "Identity details did not match."
        elif status == "Approved" and match == "full_match" and fields_match:
            identity_status = StepStatus.PASSED.value
            liveness = self.start_liveness(provider_reference=None, selfie_image=selfie_image or "")
            liveness_status = liveness.liveness_status
            failure_reason = liveness.failure_reason
        else:
            identity_status = StepStatus.PENDING.value
            failure_reason = "Identity details could not be confirmed. Check them and try again."
        # An unsaved lookup is reviewed by nobody: an unconfirmed result is the user's to fix.
        overall = (
            KycStatus.ACTION_REQUIRED
            if identity_status == StepStatus.PENDING.value
            else derive_overall_status(identity_status, liveness_status)
        )
        return VerificationStartResult(
            provider=self.provider_name,
            provider_reference=None,
            identity_status=identity_status,
            liveness_status=liveness_status,
            overall_status=overall,
            requires_code=False,
            failure_reason=failure_reason,
            raw_status=identity_status,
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

    @staticmethod
    def _selfie_part(image: str | None) -> tuple[str, bytes, str]:
        header, _, payload = (image or "").partition(",")
        formats = {"data:image/jpeg;base64": "jpeg", "data:image/png;base64": "png"}
        try:
            extension = formats[header]
            content = base64.b64decode(payload, validate=True)
            if not content or len(content) > _MAX_SELFIE_BYTES:
                raise ValueError("Empty or oversized selfie")
        except (KeyError, ValueError):
            raise VerificationError(
                code="KYC_INVALID_SELFIE",
                message="Choose a JPEG or PNG selfie of at most 2 MB.",
                status_code=422,
            ) from None
        return f"selfie.{extension}", content, f"image/{extension}"

    def start_liveness(
        self,
        *,
        provider_reference: str | None,
        selfie_image: str,
    ) -> VerificationLivenessResult:
        """Run standalone passive liveness without a session reference."""
        data = self._request(
            "POST",
            "/v3/passive-liveness/",
            files={
                "user_image": self._selfie_part(selfie_image),
                "save_api_request": (None, "false"),
            },
        )
        liveness = data.get("liveness")
        if not isinstance(liveness, dict) or not isinstance(liveness.get("status"), str):
            raise VerificationError(
                code="KYC_PROVIDER_ERROR", message="Invalid provider liveness result."
            )
        status = liveness["status"]
        failure_reason = None
        if status == "Approved":
            liveness_status = StepStatus.PASSED.value
        elif status == "Declined":
            liveness_status = StepStatus.FAILED.value
            failure_reason = "Liveness verification failed."
        else:
            raise VerificationError(
                code="KYC_PROVIDER_ERROR", message="Liveness could not be confirmed. Try again."
            )

        overall = derive_overall_status(StepStatus.PASSED.value, liveness_status)
        return VerificationLivenessResult(
            provider=self.provider_name,
            provider_reference=provider_reference,
            liveness_status=liveness_status,
            overall_status=overall,
            failure_reason=failure_reason,
            raw_status=liveness_status,
        )

    def get_status(
        self,
        *,
        provider_reference: str,
    ) -> VerificationStatusResult:
        """Query verification session decision from Didit."""
        data = self._request("GET", f"/v3/session/{provider_reference}/decision/")
        nested_decision = data.get("decision")
        decision = nested_decision if isinstance(nested_decision, dict) else data
        raw_provider_status = str(decision.get("status") or data.get("status") or "pending")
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
        decision = payload.get("decision")
        event_data = payload.get("data")
        if isinstance(decision, dict):
            data = decision
        elif isinstance(event_data, dict):
            data = event_data
        else:
            data = payload
        provider_reference = str(payload.get("session_id") or data.get("session_id") or "")
        user_reference = str(payload.get("vendor_data") or data.get("vendor_data") or "")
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
                f"{provider_reference or user_reference}:{event_type}:{raw_status}".encode()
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
        elif raw_status == "kyc expired":
            overall_status = KycStatus.REVERIFICATION_REQUIRED
            failure_reason = (
                failure_reason or "Your identity document has expired. Verify your identity again."
            )
        elif raw_status in _ACTION_REQUIRED_REASONS:
            overall_status = KycStatus.ACTION_REQUIRED
            failure_reason = failure_reason or _ACTION_REQUIRED_REASONS[raw_status]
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
            user_reference=user_reference or None,
        )
