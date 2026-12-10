"""Pydantic schemas for /api/v1/me* endpoints (E01-REQ-04)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

import phonenumbers
from pydantic import Field, field_validator, model_validator

from paysplit.common.schemas import BaseRequest, BaseResponse


class ProfileResponse(BaseResponse):
    """User profile response DTO."""

    country: str
    phone: str
    expected_salary_day: int | None = None
    next_expected_salary_date: date | None = None


class MeResponse(BaseResponse):
    """Authenticated user summary and optional profile."""

    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    role: str
    status: str
    email_verified_at: datetime | None = None
    created_at: datetime
    profile: ProfileResponse | None = None


class UpdateMeRequest(BaseRequest):
    """Patch authenticated user's name, phone and country.

    ``phone`` is interpreted in ``country`` (or the profile's existing country) and stored as
    E.164. A first-time ``phone`` must come with ``country``; ``country`` must come with ``phone``.
    """

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    phone: str | None = Field(default=None, min_length=5, max_length=32)
    country: str | None = Field(default=None, min_length=2, max_length=2)

    @field_validator("first_name", "last_name")
    @classmethod
    def _reject_blank_name(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value.strip() if value is not None else None

    @field_validator("country")
    @classmethod
    def _normalize_country(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().upper()
        if len(normalized) != 2 or not normalized.isalpha():
            raise ValueError("country must be a 2-letter ISO 3166-1 alpha-2 code.")
        return normalized

    @model_validator(mode="after")
    def _country_needs_phone(self) -> UpdateMeRequest:
        if self.country is not None and self.phone is None:
            raise ValueError("country can only be changed together with phone.")
        return self


def normalize_phone(phone: str, country: str) -> str:
    """Validate ``phone`` for ``country`` and return it in E.164 format."""
    try:
        parsed = phonenumbers.parse(phone, country)
    except phonenumbers.NumberParseException as exc:
        raise ValueError("Invalid phone number format.") from exc
    if not phonenumbers.is_valid_number(parsed) or not phonenumbers.is_valid_number_for_region(
        parsed, country
    ):
        raise ValueError(f"Phone number is not valid for country '{country}'.")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


class UpsertProfileRequest(BaseRequest):
    """Create or update country and phone profile with E.164 normalization."""

    country: str = Field(min_length=2, max_length=2)
    phone: str = Field(min_length=5, max_length=32)
    expected_salary_day: int | None = Field(default=None, ge=1, le=31)

    @field_validator("country")
    @classmethod
    def _normalize_country(cls, value: str) -> str:
        normalized = value.strip().upper()
        if len(normalized) != 2 or not normalized.isalpha():
            raise ValueError("country must be a 2-letter ISO 3166-1 alpha-2 code.")
        return normalized

    @model_validator(mode="after")
    def _validate_and_normalize_phone(self) -> UpsertProfileRequest:
        self.phone = normalize_phone(self.phone, self.country)
        return self


class ExpectedSalaryDayRequest(BaseRequest):
    expected_salary_day: int = Field(strict=True, ge=1, le=31)


class ExpectedSalaryDayResponse(BaseResponse):
    expected_salary_day: int
    next_expected_salary_date: date


class CloseAccountRequest(BaseRequest):
    """Close the signed-in user's account. Needs the password again and an explicit yes."""

    current_password: str = Field(min_length=1, max_length=128)
    confirm: Literal[True]


class CloseAccountResponse(BaseResponse):
    message: str
    closed_at: datetime
