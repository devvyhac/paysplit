"""Shared Pydantic base schemas enforcing strict input validation (INV-14, E12-S2)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, field_validator


class BaseRequest(BaseModel):
    """Base request schema rejecting unknown fields (`extra='forbid'`)."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    @field_validator("*")
    @classmethod
    def _reject_unstorable_text(cls, value: object) -> object:
        """PostgreSQL text cannot hold a NUL or an unpaired surrogate: refuse them here."""
        if isinstance(value, str) and any(
            char == "\x00" or "\ud800" <= char <= "\udfff" for char in value
        ):
            raise ValueError("Text must not contain NUL or invalid Unicode characters.")
        return value


class BaseResponse(BaseModel):
    """Base response schema supporting ORM attribute extraction."""

    model_config = ConfigDict(from_attributes=True)
