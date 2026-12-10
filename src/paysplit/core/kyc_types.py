"""Pure-Python normalized KYC status types and state derivation (AD-1, INV-13)."""

from __future__ import annotations

from enum import StrEnum


class KycStatus(StrEnum):
    """Normalized overall KYC verification status across all providers."""

    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    PENDING_REVIEW = "pending_review"
    ACTION_REQUIRED = "action_required"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVERIFICATION_REQUIRED = "reverification_required"


class StepStatus(StrEnum):
    """Normalized status for individual identity and liveness steps."""

    NOT_STARTED = "not_started"
    PENDING = "pending"
    PENDING_REVIEW = "pending_review"
    ACTION_REQUIRED = "action_required"
    PASSED = "passed"
    FAILED = "failed"


class IdType(StrEnum):
    """Supported Nigerian identity document types."""

    BVN = "bvn"
    NIN = "nin"


class RestrictedActionKind(StrEnum):
    """Financial actions gated by `assert_can_disburse` (INV-8)."""

    RULE_ACTIVATION = "rule_activation"
    SPLIT_EXECUTION = "split_execution"
    BENEFICIARY_PAYOUT = "beneficiary_payout"
    WALLET_TO_SALARY = "wallet_to_salary"


def derive_overall_status(identity_status: str, liveness_status: str) -> KycStatus:
    """Derive normalized overall KYC status from identity and liveness step states."""
    if identity_status == StepStatus.FAILED or liveness_status == StepStatus.FAILED:
        return KycStatus.REJECTED
    if identity_status == StepStatus.PASSED and liveness_status == StepStatus.PASSED:
        return KycStatus.APPROVED
    if identity_status == StepStatus.ACTION_REQUIRED:
        return KycStatus.ACTION_REQUIRED
    if liveness_status == StepStatus.PENDING_REVIEW:
        return KycStatus.PENDING_REVIEW
    if identity_status == StepStatus.NOT_STARTED and liveness_status == StepStatus.NOT_STARTED:
        return KycStatus.NOT_STARTED
    return KycStatus.IN_PROGRESS


def derive_next_action(
    overall_status: KycStatus,
    identity_status: str,
    liveness_status: str,
) -> str:
    """Determine the client's next onboarding action for GET /kyc/status (E01-REQ-08)."""
    if overall_status == KycStatus.NOT_STARTED:
        return "start_kyc"
    if overall_status == KycStatus.ACTION_REQUIRED:
        # Only a challenge code can be finished in place; anything else starts over.
        return "submit_code" if identity_status == StepStatus.ACTION_REQUIRED else "restart_kyc"
    if overall_status == KycStatus.APPROVED:
        return "complete"
    if overall_status in {KycStatus.REJECTED, KycStatus.REVERIFICATION_REQUIRED}:
        return "restart_kyc"
    if identity_status == StepStatus.PASSED and liveness_status == StepStatus.NOT_STARTED:
        return "submit_liveness"
    if (
        overall_status == KycStatus.PENDING_REVIEW
        or identity_status == StepStatus.PENDING
        or liveness_status in {StepStatus.PENDING, StepStatus.PENDING_REVIEW}
    ):
        return "await_verification"
    return "submit_liveness"
