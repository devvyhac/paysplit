"""Shared Pydantic base schemas enforcing strict input validation (INV-14, E12-S2)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class BaseRequest(BaseModel):
    """Base request schema rejecting unknown fields (`extra='forbid'`)."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )


class BaseResponse(BaseModel):
    """Base response schema supporting ORM attribute extraction."""

    model_config = ConfigDict(from_attributes=True)
