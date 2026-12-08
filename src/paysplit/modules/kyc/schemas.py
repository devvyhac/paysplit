"""Pydantic schemas for /api/v1/kyc/* endpoints with strict PII masking (INV-14)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field, field_validator

from paysplit.common.schemas import BaseRequest, BaseResponse
from paysplit.core.kyc_types import KycStatus


class StartKycRequest(BaseRequest):
    """Initiate BVN or NIN identity verification."""

    id_type: Literal["bvn", "nin"]
    identifier: str = Field(min_length=11, max_length=11)

    selfie_image: str | None = Field(default=None, min_length=10, max_length=5_000_000)

    @field_validator("identifier")
    @classmethod
    def _validate_identifier(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) != 11 or not cleaned.isdigit():
            raise ValueError("identifier must be an 11-digit numeric BVN or NIN.")
        return cleaned


class SubmitCodeRequest(BaseRequest):
    """Submit an OTP/challenge code when required by the verification provider."""

    code: str = Field(min_length=4, max_length=12)


class LivenessRequest(BaseRequest):
    """Submit a selfie/liveness payload after identity verification passes."""

    selfie_image: str = Field(min_length=10, max_length=5_000_000)


class KycStatusResponse(BaseResponse):
    """Masked KYC status and onboarding resumption response (E01-REQ-08, INV-14)."""

    verification_id: uuid.UUID | None = None
    provider: str | None = None
    id_type: str | None = None
    identifier_masked: str | None = None
    identifier_last4: str | None = None
    overall_status: KycStatus
    identity_status: str
    liveness_status: str
    tier: str
    next_action: str
    failure_reason: str | None = None
