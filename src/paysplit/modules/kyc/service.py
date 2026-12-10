"""KYC verification service, webhook state mapping, and assert_can_disburse gate."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from paysplit.adapters.verification.port import (
    VerificationError,
    VerificationWebhookEvent,
)
from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.config import Settings
from paysplit.common.errors import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from paysplit.common.security import encrypt_pii, mask_identifier
from paysplit.core.kyc_types import (
    KycStatus,
    RestrictedActionKind,
    StepStatus,
    derive_next_action,
    derive_overall_status,
)
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.kyc.models import KycEvent, KycVerification, TransactionLimit
from paysplit.modules.kyc.schemas import (
    KycStatusResponse,
    LivenessRequest,
    StartKycRequest,
    SubmitCodeRequest,
)
from paysplit.modules.notifications import money_events
from paysplit.modules.users.models import UserProfile

_RESTRICTED_ACTION_KINDS = frozenset(item.value for item in RestrictedActionKind)


def _latest_verification(
    session: Session, user_id: uuid.UUID, *, for_update: bool = False
) -> KycVerification | None:
    stmt = (
        select(KycVerification)
        .where(KycVerification.user_id == user_id)
        .order_by(KycVerification.created_at.desc(), KycVerification.id.desc())
        .limit(1)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return session.scalars(stmt).first()


def _is_standalone(ver: KycVerification) -> bool:
    """A Didit lookup has no session, so no later step can be tied to it."""
    return ver.provider == "didit" and ver.provider_reference is None


def _can_retry_standalone_lookup(ver: KycVerification) -> bool:
    """The check is undecided and only starting over can finish it."""
    if not _is_standalone(ver):
        return False
    unconfirmed = (
        ver.overall_status == KycStatus.PENDING_REVIEW.value
        and ver.identity_status == StepStatus.PENDING.value
    )
    without_liveness = (
        ver.overall_status == KycStatus.IN_PROGRESS.value
        and ver.identity_status == StepStatus.PASSED.value
        and ver.liveness_status == StepStatus.NOT_STARTED.value
    )
    return unconfirmed or without_liveness


def _next_action(ver: KycVerification) -> str:
    if _can_retry_standalone_lookup(ver):
        return "restart_kyc"
    return derive_next_action(
        KycStatus(ver.overall_status), ver.identity_status, ver.liveness_status
    )


def _to_status_response(ver: KycVerification | None) -> KycStatusResponse:
    if ver is None:
        return KycStatusResponse(
            overall_status=KycStatus.NOT_STARTED,
            identity_status=StepStatus.NOT_STARTED.value,
            liveness_status=StepStatus.NOT_STARTED.value,
            tier="unverified",
            next_action="start_kyc",
        )
    overall = KycStatus(ver.overall_status)
    return KycStatusResponse(
        verification_id=ver.id,
        provider=ver.provider,
        id_type=ver.id_type,
        identifier_masked=mask_identifier("*******" + ver.identifier_last4),
        identifier_last4=ver.identifier_last4,
        overall_status=overall,
        identity_status=ver.identity_status,
        liveness_status=ver.liveness_status,
        tier=ver.tier,
        next_action=_next_action(ver),
        failure_reason=ver.failure_reason,
    )


def _raise_for_verification_error(exc: VerificationError) -> AppError:
    return AppError(
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
    )


def _check_can_start(existing: KycVerification | None) -> None:
    if existing is not None and existing.overall_status == KycStatus.APPROVED.value:
        raise ConflictError(
            code="KYC_ALREADY_APPROVED",
            message="KYC verification is already approved.",
        )
    if existing is None or _next_action(existing) == "restart_kyc":
        return
    if existing.overall_status in {
        KycStatus.IN_PROGRESS.value,
        KycStatus.PENDING_REVIEW.value,
        KycStatus.ACTION_REQUIRED.value,
    }:
        raise ConflictError(
            code="KYC_IN_PROGRESS",
            message="A KYC verification is already in progress.",
        )


def start_kyc(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    verification_router: VerificationRouter,
    user: User,
    payload: StartKycRequest,
    ip_address: str | None = None,
) -> KycStatusResponse:
    """Start BVN/NIN KYC without holding DB locks during provider HTTP calls (AD-2)."""
    with session_factory() as session:
        profile = session.scalars(select(UserProfile).where(UserProfile.user_id == user.id)).first()
        if profile is None:
            raise AppError(
                status_code=422,
                code="PROFILE_REQUIRED",
                message="Please complete your country and phone profile before starting KYC.",
                details={"next_step": "complete_profile"},
            )
        existing = _latest_verification(session, user.id)
        _check_can_start(existing)
        try:
            provider = verification_router.get_provider(profile.country)
        except VerificationError as exc:
            raise _raise_for_verification_error(exc) from exc
        phone = profile.phone
        first_name = user.first_name
        last_name = user.last_name
        user_id = user.id
        user_role = user.role

    try:
        result = provider.start_kyc(
            user_id=str(user_id),
            id_type=payload.id_type,
            identifier=payload.identifier,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            selfie_image=payload.selfie_image,
        )
    except VerificationError as exc:
        raise _raise_for_verification_error(exc) from exc

    encrypted = encrypt_pii(payload.identifier, settings.PII_ENCRYPTION_KEY)
    last4 = payload.identifier[-4:]

    with session_factory() as session:
        session.execute(select(User.id).where(User.id == user_id).with_for_update())
        _check_can_start(_latest_verification(session, user_id))
        ver = KycVerification(
            user_id=user_id,
            provider=result.provider,
            provider_reference=result.provider_reference,
            overall_status=result.overall_status.value,
            id_type=payload.id_type,
            identifier_encrypted=encrypted,
            identifier_last4=last4,
            identity_status=result.identity_status,
            liveness_status=result.liveness_status,
            tier="verified" if result.overall_status == KycStatus.APPROVED else "unverified",
            failure_reason=result.failure_reason,
        )
        session.add(ver)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise ConflictError(
                code="KYC_DUPLICATE_REFERENCE",
                message="A KYC verification with this provider reference already exists.",
            ) from exc
        session.add(
            KycEvent(
                verification_id=ver.id,
                raw_status=result.raw_status or result.overall_status.value,
                mapped_status=result.overall_status.value,
                payload_reference=result.provider_reference,
            )
        )
        money_events.kyc_result(session, ver=ver, previous_status=None)
        audit_service.record(
            session,
            action="kyc.started",
            actor_user_id=user_id,
            actor_role=user_role,
            target_type="kyc_verification",
            target_id=str(ver.id),
            ip_address=ip_address,
            metadata={
                "provider": result.provider,
                "id_type": payload.id_type,
                "identifier_last4": last4,
                "overall_status": result.overall_status.value,
            },
        )
        session.commit()
        session.refresh(ver)
        return _to_status_response(ver)


def submit_code(
    session_factory: sessionmaker[Session],
    *,
    verification_router: VerificationRouter,
    user: User,
    payload: SubmitCodeRequest,
    ip_address: str | None = None,
) -> KycStatusResponse:
    """Validate an OTP/challenge code with the verification provider (AD-2)."""
    with session_factory() as session:
        ver = _latest_verification(session, user.id)
        if ver is None:
            raise NotFoundError(code="KYC_NOT_FOUND", message="No KYC verification found.")
        if ver.overall_status == KycStatus.APPROVED.value:
            raise ConflictError(
                code="KYC_ALREADY_APPROVED",
                message="KYC verification is already approved.",
            )
        if ver.identity_status != StepStatus.ACTION_REQUIRED.value:
            raise ConflictError(
                code="KYC_CODE_NOT_REQUIRED",
                message="No challenge code is currently required for this verification.",
            )
        if not ver.provider_reference:
            raise BadRequestError(
                code="KYC_INVALID_STATE",
                message="Verification is missing a provider reference.",
            )
        provider = verification_router.get_provider_by_name(ver.provider)
        if provider is None:
            raise AppError(
                status_code=503,
                code="KYC_PROVIDER_UNAVAILABLE",
                message=f"Verification provider '{ver.provider}' is not registered.",
            )
        ver_id = ver.id
        provider_ref = ver.provider_reference
        user_id = user.id
        user_role = user.role

    try:
        code_result = provider.submit_code(
            provider_reference=provider_ref,
            code=payload.code,
        )
    except VerificationError as exc:
        raise _raise_for_verification_error(exc) from exc

    with session_factory() as session:
        ver = session.scalars(
            select(KycVerification).where(KycVerification.id == ver_id).with_for_update()
        ).first()
        if ver is None:
            raise NotFoundError(code="KYC_NOT_FOUND", message="No KYC verification found.")
        if ver.overall_status in {
            KycStatus.APPROVED.value,
            KycStatus.REJECTED.value,
            KycStatus.REVERIFICATION_REQUIRED.value,
        }:
            return _to_status_response(ver)

        session.add(
            KycEvent(
                verification_id=ver.id,
                raw_status=(
                    code_result.raw_status or ("verified" if code_result.verified else "failed")
                ),
                mapped_status=code_result.overall_status.value,
                payload_reference=provider_ref,
            )
        )
        if not code_result.verified:
            audit_service.record(
                session,
                action="kyc.code_failed",
                actor_user_id=user_id,
                actor_role=user_role,
                target_type="kyc_verification",
                target_id=str(ver.id),
                ip_address=ip_address,
                metadata={"provider": ver.provider},
            )
            session.commit()
            raise BadRequestError(
                code="KYC_CHALLENGE_FAILED",
                message=code_result.failure_reason or "Invalid or expired verification code.",
            )

        previous_status = ver.overall_status
        ver.identity_status = code_result.identity_status
        ver.overall_status = derive_overall_status(
            code_result.identity_status,
            ver.liveness_status,
        ).value
        ver.failure_reason = None
        money_events.kyc_result(session, ver=ver, previous_status=previous_status)
        audit_service.record(
            session,
            action="kyc.code_verified",
            actor_user_id=user_id,
            actor_role=user_role,
            target_type="kyc_verification",
            target_id=str(ver.id),
            ip_address=ip_address,
            metadata={"provider": ver.provider, "overall_status": ver.overall_status},
        )
        session.commit()
        session.refresh(ver)
        return _to_status_response(ver)


def start_liveness(
    session_factory: sessionmaker[Session],
    *,
    verification_router: VerificationRouter,
    user: User,
    payload: LivenessRequest,
    ip_address: str | None = None,
) -> KycStatusResponse:
    """Submit selfie/liveness check after identity step passes (AD-2)."""
    with session_factory() as session:
        ver = _latest_verification(session, user.id)
        if ver is None:
            raise NotFoundError(code="KYC_NOT_FOUND", message="No KYC verification found.")
        if ver.overall_status == KycStatus.APPROVED.value:
            raise ConflictError(
                code="KYC_ALREADY_APPROVED",
                message="KYC verification is already approved.",
            )
        if ver.identity_status != StepStatus.PASSED.value:
            raise ConflictError(
                code="KYC_IDENTITY_NOT_PASSED",
                message="Identity verification must pass before submitting liveness.",
            )
        if _is_standalone(ver):
            # A new selfie here would not be matched against the identity photo.
            raise ConflictError(
                code="KYC_RESTART_REQUIRED",
                message="Start verification again with your identity number and a selfie.",
            )
        if not ver.provider_reference:
            raise BadRequestError(
                code="KYC_INVALID_STATE",
                message="Verification is missing a provider reference.",
            )
        provider = verification_router.get_provider_by_name(ver.provider)
        if provider is None:
            raise AppError(
                status_code=503,
                code="KYC_PROVIDER_UNAVAILABLE",
                message=f"Verification provider '{ver.provider}' is not registered.",
            )
        ver_id = ver.id
        provider_ref = ver.provider_reference
        user_id = user.id
        user_role = user.role

    try:
        liveness_result = provider.start_liveness(
            provider_reference=provider_ref,
            selfie_image=payload.selfie_image,
        )
    except VerificationError as exc:
        raise _raise_for_verification_error(exc) from exc

    with session_factory() as session:
        ver = session.scalars(
            select(KycVerification).where(KycVerification.id == ver_id).with_for_update()
        ).first()
        if ver is None:
            raise NotFoundError(code="KYC_NOT_FOUND", message="No KYC verification found.")
        if ver.overall_status in {
            KycStatus.APPROVED.value,
            KycStatus.REJECTED.value,
            KycStatus.REVERIFICATION_REQUIRED.value,
        }:
            return _to_status_response(ver)

        previous_status = ver.overall_status
        ver.liveness_status = liveness_result.liveness_status
        # Approval of a session-based check comes from the provider's callback.
        if liveness_result.overall_status == KycStatus.APPROVED:
            ver.overall_status = KycStatus.PENDING_REVIEW.value
        else:
            ver.overall_status = liveness_result.overall_status.value
        ver.failure_reason = liveness_result.failure_reason
        money_events.kyc_result(session, ver=ver, previous_status=previous_status)

        session.add(
            KycEvent(
                verification_id=ver.id,
                raw_status=liveness_result.raw_status or ver.liveness_status,
                mapped_status=ver.overall_status,
                payload_reference=provider_ref,
            )
        )
        audit_service.record(
            session,
            action="kyc.liveness_submitted",
            actor_user_id=user_id,
            actor_role=user_role,
            target_type="kyc_verification",
            target_id=str(ver.id),
            ip_address=ip_address,
            metadata={"provider": ver.provider, "overall_status": ver.overall_status},
        )
        session.commit()
        session.refresh(ver)
        return _to_status_response(ver)


def get_status(session: Session, *, user: User) -> KycStatusResponse:
    """Return current masked KYC status and next_action for onboarding resumption."""
    ver = _latest_verification(session, user.id)
    return _to_status_response(ver)


def _unreferenced_verification(
    session: Session, event: VerificationWebhookEvent
) -> KycVerification | None:
    """The verification a callback is about when no stored reference can match it.

    Didit's standalone checks return no reference, so the callback is matched on the user id we
    sent as `vendor_data`. Only the user's latest check qualifies, and only while it is undecided.
    The exception is an expired document, which withdraws an approval and can never grant one.
    """
    try:
        user_id = uuid.UUID(event.user_reference or "")
    except ValueError:
        return None
    ver = _latest_verification(session, user_id, for_update=True)
    open_to = {
        KycStatus.IN_PROGRESS.value,
        KycStatus.PENDING_REVIEW.value,
        KycStatus.ACTION_REQUIRED.value,
    }
    if event.overall_status == KycStatus.REVERIFICATION_REQUIRED:
        open_to.add(KycStatus.APPROVED.value)
    if (
        ver is None
        or ver.provider != event.provider
        or ver.provider_reference is not None
        or ver.overall_status not in open_to
    ):
        return None
    return ver


def apply_webhook_event(
    session: Session,
    *,
    event: VerificationWebhookEvent,
) -> KycVerification | None:
    """Apply a verified KYC webhook event within the caller's DB transaction."""
    ver = None
    if event.provider_reference:
        ver = session.scalars(
            select(KycVerification)
            .where(
                KycVerification.provider_reference == event.provider_reference,
                KycVerification.provider == event.provider,
            )
            .with_for_update()
        ).first()
    if ver is None:
        ver = _unreferenced_verification(session, event)
    if ver is None:
        return None
    previous_status = ver.overall_status

    if (
        ver.overall_status in {KycStatus.APPROVED.value, KycStatus.REVERIFICATION_REQUIRED.value}
        and event.overall_status != KycStatus.REVERIFICATION_REQUIRED
    ):
        return ver
    # A session that merely ran out cannot reopen a rejection; a reviewer's resubmission can.
    if (
        ver.overall_status == KycStatus.REJECTED.value
        and event.overall_status == KycStatus.ACTION_REQUIRED
        and event.raw_status != "resubmitted"
    ):
        return ver
    # Neither status is a result, so the user's pending action still stands.
    if ver.overall_status == KycStatus.ACTION_REQUIRED.value and event.raw_status in {
        "not started",
        "in progress",
    }:
        return ver

    if event.identity_status is not None and (
        (
            ver.identity_status == StepStatus.PENDING.value
            and event.identity_status == StepStatus.PASSED.value
        )
        or (
            ver.identity_status != StepStatus.PASSED.value
            and event.identity_status != StepStatus.PASSED.value
        )
        or event.identity_status == StepStatus.FAILED.value
    ):
        ver.identity_status = event.identity_status
    elif (
        event.overall_status == KycStatus.APPROVED
        and ver.identity_status == StepStatus.PENDING.value
    ):
        ver.identity_status = StepStatus.PASSED.value
    if event.liveness_status is not None:
        ver.liveness_status = event.liveness_status

    if event.overall_status == KycStatus.REVERIFICATION_REQUIRED:
        new_overall = KycStatus.REVERIFICATION_REQUIRED
        ver.identity_status = StepStatus.NOT_STARTED.value
        ver.liveness_status = StepStatus.NOT_STARTED.value
    elif event.overall_status == KycStatus.ACTION_REQUIRED:
        # Pending, so that an approval after the redone steps can still pass the identity.
        new_overall = KycStatus.ACTION_REQUIRED
        ver.identity_status = StepStatus.PENDING.value
        ver.liveness_status = StepStatus.NOT_STARTED.value
    else:
        new_overall = derive_overall_status(ver.identity_status, ver.liveness_status)

    ver.overall_status = new_overall.value
    if new_overall == KycStatus.APPROVED:
        ver.tier = "verified"
        ver.failure_reason = None
    elif new_overall in {
        KycStatus.ACTION_REQUIRED,
        KycStatus.REJECTED,
        KycStatus.REVERIFICATION_REQUIRED,
    }:
        ver.tier = "unverified"
        ver.failure_reason = event.failure_reason or ver.failure_reason

    session.add(
        KycEvent(
            verification_id=ver.id,
            raw_status=event.raw_status or new_overall.value,
            mapped_status=new_overall.value,
            payload_reference=event.event_key,
        )
    )
    money_events.kyc_result(session, ver=ver, previous_status=previous_status)
    audit_service.record(
        session,
        action="kyc.status_updated",
        actor_role="system",
        target_type="kyc_verification",
        target_id=str(ver.id),
        metadata={
            "provider": event.provider,
            "event_key": event.event_key,
            "overall_status": new_overall.value,
            "tier": ver.tier,
        },
    )
    return ver


def assert_kyc_approved(
    session: Session, user: User, *, action: str, for_update: bool = False
) -> KycVerification:
    """Verify user is active and KYC-approved without requiring a synthetic amount (AD-9)."""
    if user.status != "active":
        raise ForbiddenError(
            code="ACCOUNT_INACTIVE",
            message="Your account is not active.",
            details={"next_step": "contact_support", "action": action},
        )

    ver = _latest_verification(session, user.id, for_update=for_update)
    if ver is None or ver.overall_status != KycStatus.APPROVED.value:
        next_step = "start_kyc" if ver is None else _next_action(ver)
        raise ForbiddenError(
            code="KYC_REQUIRED",
            message="Complete and pass KYC verification before performing this action.",
            details={
                "next_step": next_step,
                "action": action,
                "overall_status": ver.overall_status if ver is not None else "not_started",
            },
        )

    return ver


def tier_limit(session: Session, tier: str) -> TransactionLimit | None:
    """The caps of a KYC tier; a tier without a row may not disburse anything."""
    return session.scalars(select(TransactionLimit).where(TransactionLimit.tier == tier)).first()


def assert_can_disburse(
    session: Session,
    user: User,
    amount_kobo: int,
    kind: str | RestrictedActionKind,
    *,
    daily_spent_kobo: int = 0,
    monthly_spent_kobo: int = 0,
    for_update: bool = False,
) -> None:
    """Centralized backend eligibility & tier limit gate (INV-8, E01-REQ-07)."""
    if amount_kobo <= 0 or daily_spent_kobo < 0 or monthly_spent_kobo < 0:
        raise BadRequestError(
            code="INVALID_AMOUNT",
            message="Disbursement amount must be positive and spent totals non-negative.",
        )
    action_kind = kind.value if isinstance(kind, RestrictedActionKind) else str(kind)
    if action_kind not in _RESTRICTED_ACTION_KINDS:
        raise BadRequestError(
            code="INVALID_DISBURSEMENT_KIND",
            message=f"Unsupported restricted action kind '{action_kind}'.",
        )

    if user.status != "active":
        raise ForbiddenError(
            code="ACCOUNT_INACTIVE",
            message="Your account is not active.",
            details={"next_step": "contact_support", "action": action_kind},
        )

    ver = _latest_verification(session, user.id, for_update=for_update)
    if ver is None or ver.overall_status != KycStatus.APPROVED.value:
        next_step = "start_kyc" if ver is None else _next_action(ver)
        raise ForbiddenError(
            code="KYC_REQUIRED",
            message="Complete and pass KYC verification before performing this action.",
            details={
                "next_step": next_step,
                "action": action_kind,
                "overall_status": ver.overall_status if ver is not None else "not_started",
            },
        )

    limit = tier_limit(session, ver.tier)
    per_transfer_cap = limit.per_transfer_cap_kobo if limit is not None else 0
    if limit is None or amount_kobo > per_transfer_cap:
        raise ForbiddenError(
            code="TIER_LIMIT_EXCEEDED",
            message="Amount exceeds your current tier per-transfer limit.",
            details={
                "next_step": "reduce_amount_or_upgrade_tier",
                "action": action_kind,
                "tier": ver.tier,
                "per_transfer_cap_kobo": per_transfer_cap,
                "requested_amount_kobo": amount_kobo,
            },
        )
    if daily_spent_kobo + amount_kobo > limit.daily_cap_kobo:
        raise ForbiddenError(
            code="TIER_LIMIT_EXCEEDED",
            message="Amount exceeds your current tier daily transaction limit.",
            details={
                "next_step": "wait_for_daily_reset_or_reduce_amount",
                "action": action_kind,
                "tier": ver.tier,
                "daily_cap_kobo": limit.daily_cap_kobo,
                "daily_spent_kobo": daily_spent_kobo,
                "requested_amount_kobo": amount_kobo,
            },
        )
    if monthly_spent_kobo + amount_kobo > limit.monthly_cap_kobo:
        raise ForbiddenError(
            code="TIER_LIMIT_EXCEEDED",
            message="Amount exceeds your current tier monthly transaction limit.",
            details={
                "next_step": "wait_for_monthly_reset_or_reduce_amount",
                "action": action_kind,
                "tier": ver.tier,
                "monthly_cap_kobo": limit.monthly_cap_kobo,
                "monthly_spent_kobo": monthly_spent_kobo,
                "requested_amount_kobo": amount_kobo,
            },
        )
