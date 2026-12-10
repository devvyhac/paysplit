"""Business logic for user profile management (E01-REQ-04)."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.common.errors import AppError, ConflictError
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.users.models import UserProfile
from paysplit.modules.users.schemas import (
    ExpectedSalaryDayRequest,
    ExpectedSalaryDayResponse,
    MeResponse,
    ProfileResponse,
    UpdateMeRequest,
    UpsertProfileRequest,
    normalize_phone,
)


def _get_profile(session: Session, user_id: object) -> UserProfile | None:
    return session.scalars(select(UserProfile).where(UserProfile.user_id == user_id)).first()


def lagos_today() -> date:
    """Salary dates are calendar days in Lagos."""
    return datetime.now(ZoneInfo("Africa/Lagos")).date()


def _profile_response(profile: UserProfile) -> ProfileResponse:
    response = ProfileResponse.model_validate(profile)
    if profile.expected_salary_day is not None:
        response.next_expected_salary_date = _next_salary_date(
            profile.expected_salary_day, lagos_today()
        )
    return response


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
        created_at=user.created_at,
        profile=_profile_response(profile) if profile is not None else None,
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

    if payload.phone is not None:
        profile = _get_profile(session, user.id)
        country = payload.country or (profile.country if profile is not None else None)
        if country is None:
            raise AppError(
                code="COUNTRY_REQUIRED",
                message="country is required the first time you set a phone number.",
                status_code=422,
            )
        try:
            phone = normalize_phone(payload.phone, country)
        except ValueError as exc:
            raise AppError(code="INVALID_PHONE", message=str(exc), status_code=422) from exc
        if profile is None:
            session.add(UserProfile(user_id=user.id, country=country, phone=phone))
            changed.extend(["phone", "country"])
        else:
            if profile.phone != phone:
                profile.phone = phone
                changed.append("phone")
            if profile.country != country:
                profile.country = country
                changed.append("country")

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
    return _profile_response(profile)


def _next_salary_date(day: int, today: date) -> date:
    month_end = date(today.year, today.month, monthrange(today.year, today.month)[1])
    candidate = month_end.replace(day=min(day, month_end.day))
    if candidate >= today:
        return candidate
    next_month = month_end + timedelta(days=1)
    return next_month.replace(day=min(day, monthrange(next_month.year, next_month.month)[1]))


def last_expected_salary_date(day: int, on: date) -> date:
    """The latest expected salary date that is not after ``on``."""
    in_month = date(on.year, on.month, min(day, monthrange(on.year, on.month)[1]))
    if in_month <= on:
        return in_month
    previous = date(on.year, on.month, 1) - timedelta(days=1)
    return previous.replace(day=min(day, previous.day))


def set_expected_salary_day(
    session: Session,
    *,
    user: User,
    payload: ExpectedSalaryDayRequest,
    ip_address: str | None = None,
) -> ExpectedSalaryDayResponse:
    profile = session.scalar(
        select(UserProfile).where(UserProfile.user_id == user.id).with_for_update()
    )
    if profile is None:
        raise AppError(
            status_code=422,
            code="PROFILE_REQUIRED",
            message="Set up your profile before setting an expected salary day.",
        )

    day = payload.expected_salary_day
    profile.expected_salary_day = day
    audit_service.record(
        session,
        action="user.profile_updated",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user_profile",
        target_id=str(profile.id),
        ip_address=ip_address,
        metadata={"fields": ["expected_salary_day"]},
    )
    session.commit()
    return ExpectedSalaryDayResponse(
        expected_salary_day=day,
        next_expected_salary_date=_next_salary_date(day, lagos_today()),
    )
