"""VerificationProvider protocol and normalized DTOs (AD-1, INV-13)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from paysplit.core.kyc_types import KycStatus


class VerificationError(Exception):
    """Typed error raised by verification adapters or country routing."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        status_code: int = 502,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class VerificationStartResult:
    """Result of initiating identity verification with a provider."""

    provider: str
    provider_reference: str | None
    identity_status: str
    liveness_status: str
    overall_status: KycStatus
    requires_code: bool = False
    failure_reason: str | None = None
    raw_status: str = ""


@dataclass(frozen=True, slots=True)
class VerificationCodeResult:
    """Result of submitting a provider challenge/OTP code."""

    provider: str
    provider_reference: str
    identity_status: str
    overall_status: KycStatus
    verified: bool
    failure_reason: str | None = None
    raw_status: str = ""


@dataclass(frozen=True, slots=True)
class VerificationLivenessResult:
    """Result of submitting a selfie/liveness check."""

    provider: str
    provider_reference: str | None
    liveness_status: str
    overall_status: KycStatus
    failure_reason: str | None = None
    raw_status: str = ""


@dataclass(frozen=True, slots=True)
class VerificationStatusResult:
    """Current verification status fetched from the provider."""

    provider: str
    provider_reference: str
    identity_status: str
    liveness_status: str
    overall_status: KycStatus
    failure_reason: str | None = None
    raw_status: str = ""


@dataclass(frozen=True, slots=True)
class VerificationWebhookEvent:
    """Normalized webhook event parsed from a provider callback."""

    provider: str
    event_key: str
    event_type: str
    provider_reference: str
    identity_status: str | None = None
    liveness_status: str | None = None
    overall_status: KycStatus | None = None
    raw_status: str = ""
    failure_reason: str | None = None
    # The user id we gave the provider, echoed back (Didit `vendor_data`).
    user_reference: str | None = None


class VerificationProvider(Protocol):
    """Vendor-agnostic KYC verification port (INV-13)."""

    provider_name: str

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
        """Initiate identity verification (e.g. BVN or NIN)."""
        ...

    def submit_code(
        self,
        *,
        provider_reference: str,
        code: str,
    ) -> VerificationCodeResult:
        """Submit an OTP/challenge code if required by the provider."""
        ...

    def start_liveness(
        self,
        *,
        provider_reference: str | None,
        selfie_image: str,
    ) -> VerificationLivenessResult:
        """Submit selfie/liveness payload to the provider."""
        ...

    def get_status(
        self,
        *,
        provider_reference: str,
    ) -> VerificationStatusResult:
        """Query current verification status from the provider."""
        ...

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str | None,
    ) -> bool:
        """Verify provider webhook HMAC signature against raw request bytes."""
        ...

    def parse_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> VerificationWebhookEvent:
        """Parse a verified webhook payload into normalized event fields."""
        ...
