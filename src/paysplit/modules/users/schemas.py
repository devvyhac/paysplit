"""Pydantic schemas for /api/v1/me* endpoints (E01-REQ-04)."""

from __future__ import annotations

import uuid
from datetime import date, datetime

import phonenumbers
from pydantic import Field, field_validator, model_validator

from paysplit.common.schemas import BaseRequest, BaseResponse


class ProfileResponse(BaseResponse):
    """User profile response DTO."""

    country: str
    phone: str
    expected_salary_day: int | None = None


class MeResponse(BaseResponse):
    """Authenticated user summary and optional profile."""

    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    role: str
    status: str
    email_verified_at: datetime | None = None
    profile: ProfileResponse | None = None


class UpdateMeRequest(BaseRequest):
    """Patch authenticated user's basic fields."""

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("first_name", "last_name")
    @classmethod
    def _reject_blank_name(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value.strip() if value is not None else None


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
        try:
            parsed = phonenumbers.parse(self.phone, self.country)
        except phonenumbers.NumberParseException as exc:
            raise ValueError("Invalid phone number format.") from exc

        if not phonenumbers.is_valid_number(parsed) or not phonenumbers.is_valid_number_for_region(
            parsed, self.country
        ):
            raise ValueError(f"Phone number is not valid for country '{self.country}'.")

        self.phone = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
        return self


class ExpectedSalaryDayRequest(BaseRequest):
    expected_salary_day: int = Field(strict=True, ge=1, le=31)


class ExpectedSalaryDayResponse(BaseResponse):
    expected_salary_day: int
    next_expected_salary_date: date
