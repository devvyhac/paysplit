"""Business logic for user profile management (E01-REQ-04)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.common.errors import ConflictError
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.users.models import UserProfile
from paysplit.modules.users.schemas import (
    MeResponse,
    ProfileResponse,
    UpdateMeRequest,
    UpsertProfileRequest,
)


def _get_profile(session: Session, user_id: object) -> UserProfile | None:
    return session.scalars(select(UserProfile).where(UserProfile.user_id == user_id)).first()


def get_me(session: Session, *, user: User) -> MeResponse:
    """Return the authenticated user and their profile if present."""
    profile = _get_profile(session, user.id)
    return MeResponse(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        role=user.role,
        status=user.status,
        email_verified_at=user.email_verified_at,
        profile=ProfileResponse.model_validate(profile) if profile is not None else None,
    )


def update_me(
    session: Session,
    *,
    user: User,
    payload: UpdateMeRequest,
    ip_address: str | None = None,
) -> MeResponse:
    """Update editable fields on the authenticated user."""
    changed: list[str] = []
    if payload.first_name is not None and payload.first_name != user.first_name:
        user.first_name = payload.first_name
        changed.append("first_name")
    if payload.last_name is not None and payload.last_name != user.last_name:
        user.last_name = payload.last_name
        changed.append("last_name")

    if changed:
        audit_service.record(
            session,
            action="user.updated",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
            metadata={"fields": changed},
        )
        session.commit()
        session.refresh(user)

    return get_me(session, user=user)


def upsert_profile(
    session: Session,
    *,
    user: User,
    payload: UpsertProfileRequest,
    ip_address: str | None = None,
) -> ProfileResponse:
    """Create or update the user's country, normalized E.164 phone, and expected salary day."""
    profile = _get_profile(session, user.id)
    if profile is None:
        profile = UserProfile(
            user_id=user.id,
            country=payload.country,
            phone=payload.phone,
            expected_salary_day=payload.expected_salary_day,
        )
        session.add(profile)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise ConflictError(
                code="PROFILE_CONFLICT",
                message="Profile already exists for this user.",
            ) from exc
    else:
        profile.country = payload.country
        profile.phone = payload.phone
        if "expected_salary_day" in payload.model_fields_set:
            profile.expected_salary_day = payload.expected_salary_day

    audit_service.record(
        session,
        action="user.profile_updated",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user_profile",
        target_id=str(profile.id),
        ip_address=ip_address,
        metadata={"country": profile.country},
    )
    session.commit()
    session.refresh(profile)
    return ProfileResponse.model_validate(profile)
