"""Request and response schemas for split rules."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from paysplit.common.schemas import BaseRequest, BaseResponse

DestinationType = Literal["wallet", "beneficiary"]
RuleMethod = Literal["fixed", "percentage"]
RuleStatus = Literal["draft", "active", "paused", "deleted"]


def _validate_rule_name(name: str) -> str:
    if "\x00" in name:
        raise ValueError("Name must not contain a NUL character.")
    return name


RuleName = Annotated[str, Field(min_length=1, max_length=100), AfterValidator(_validate_rule_name)]
RuleValue = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
RulePriority = Annotated[int, Field(strict=True, ge=1, le=10)]


class SplitRuleCreateRequest(BaseRequest):
    name: RuleName
    destination_type: DestinationType
    wallet_id: uuid.UUID | None = None
    beneficiary_id: uuid.UUID | None = None
    method: RuleMethod
    value: RuleValue
    priority: RulePriority

    @model_validator(mode="after")
    def validate_configuration(self) -> SplitRuleCreateRequest:
        if (self.wallet_id is not None, self.beneficiary_id is not None) != (
            self.destination_type == "wallet",
            self.destination_type == "beneficiary",
        ):
            raise ValueError("Provide exactly one destination ID matching destination_type.")
        if self.method == "percentage" and self.value > 10000:
            raise ValueError("Percentage value must be at most 10000 basis points.")
        return self


class SplitRuleUpdateRequest(BaseRequest):
    name: RuleName | None = None
    destination_type: DestinationType | None = None
    wallet_id: uuid.UUID | None = None
    beneficiary_id: uuid.UUID | None = None
    method: RuleMethod | None = None
    value: RuleValue | None = None
    priority: RulePriority | None = None


class SplitRuleResponse(BaseResponse):
    id: uuid.UUID
    name: str
    destination_type: DestinationType
    wallet_id: uuid.UUID | None
    beneficiary_id: uuid.UUID | None
    method: RuleMethod
    value: int
    priority: int
    status: RuleStatus
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime
