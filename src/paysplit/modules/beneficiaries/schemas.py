"""Pydantic schemas for /api/v1/banks and /api/v1/beneficiaries (E03-REQ-02, E03-REQ-03)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from paysplit.common.pagination import ExistingRuleSummary
from paysplit.common.schemas import BaseRequest, BaseResponse

BeneficiaryCategory = Literal[
    "family",
    "personal",
    "rent",
    "utilities",
    "education",
    "bills",
    "other",
]


class BankItemResponse(BaseResponse):
    """Supported Nigerian bank entry."""

    name: str
    code: str
    slug: str
    currency: str = "NGN"
    active: bool = True


class BankListResponse(BaseResponse):
    """List of supported banks."""

    banks: list[BankItemResponse]


class BeneficiaryResolveRequest(BaseRequest):
    """Request payload for resolving a bank account number via Paystack."""

    bank_code: str = Field(min_length=1, max_length=32)
    account_number: str = Field(min_length=10, max_length=10, pattern=r"^\d{10}$")


class ResolvedAccountResponse(BaseResponse):
    """Server-verified bank account holder details."""

    account_number: str
    account_name: str
    bank_code: str


class BeneficiaryCreateRequest(BaseRequest):
    """Request payload for saving a verified external beneficiary."""

    name: str = Field(min_length=1, max_length=100)
    category: BeneficiaryCategory
    bank_code: str = Field(min_length=1, max_length=32)
    bank_name: str | None = Field(
        default=None,
        max_length=128,
        description="Ignored: the name comes from the bank list entry for bank_code.",
    )
    account_number: str = Field(min_length=10, max_length=10, pattern=r"^\d{10}$")
    narration: str | None = Field(default=None, max_length=255)


class BeneficiaryUpdateRequest(BaseRequest):
    """Request payload for updating a saved beneficiary."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    category: BeneficiaryCategory | None = None
    bank_code: str | None = Field(default=None, min_length=1, max_length=32)
    bank_name: str | None = Field(
        default=None,
        max_length=128,
        description="Ignored: the name comes from the bank list entry for bank_code.",
    )
    account_number: str | None = Field(
        default=None,
        min_length=10,
        max_length=10,
        pattern=r"^\d{10}$",
    )
    narration: str | None = Field(default=None, max_length=255)


class BeneficiaryResponse(BaseResponse):
    """Serialized beneficiary with masked account number (INV-14)."""

    id: uuid.UUID
    name: str
    category: str
    bank_code: str
    bank_name: str
    account_number_masked: str
    account_last4: str
    account_name: str
    total_sent_kobo: int
    narration: str | None = None
    existing_rule: ExistingRuleSummary | None = None
    removed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class BeneficiaryListResponse(BaseResponse):
    """Cursor-paginated list of beneficiaries."""

    items: list[BeneficiaryResponse]
    next_cursor: str | None = None
