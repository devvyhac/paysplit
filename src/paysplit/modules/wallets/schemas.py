"""Pydantic schemas for /api/v1/wallets endpoints (E03-REQ-01, INV-1)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, StrictInt

from paysplit.common.pagination import ExistingRuleSummary
from paysplit.common.schemas import BaseRequest, BaseResponse

# The largest amount the database column holds.
MAX_AMOUNT_KOBO = 2**63 - 1

WalletCategory = Literal[
    "savings",
    "emergency",
    "rent",
    "bills",
    "education",
    "travel",
    "investment",
    "other",
]


class WalletCreateRequest(BaseRequest):
    """Request payload for creating an internal savings wallet."""

    name: str = Field(min_length=1, max_length=100)
    category: WalletCategory
    description: str | None = Field(default=None, max_length=2000)
    target_amount_kobo: StrictInt | None = Field(default=None, gt=0, le=MAX_AMOUNT_KOBO)


class WalletUpdateRequest(BaseRequest):
    """Request payload for updating a wallet's metadata or savings target."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    category: WalletCategory | None = None
    description: str | None = Field(default=None, max_length=2000)
    target_amount_kobo: StrictInt | None = Field(default=None, gt=0, le=MAX_AMOUNT_KOBO)


class WalletResponse(BaseResponse):
    """Serialized wallet with ledger-derived integer kobo balance."""

    id: uuid.UUID
    name: str
    category: str
    description: str | None = None
    target_amount_kobo: int | None = None
    balance_kobo: int
    total_allocated_kobo: int
    total_moved_back_kobo: int
    currency: str
    ledger_account_id: uuid.UUID
    existing_rule: ExistingRuleSummary | None = None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WalletListResponse(BaseResponse):
    """Cursor-paginated list of wallets."""

    items: list[WalletResponse]
    next_cursor: str | None = None


class WalletToSalaryRequest(BaseRequest):
    amount_kobo: StrictInt = Field(gt=0, le=100_000_000_000)


class WalletToSalaryResponse(BaseResponse):
    wallet_id: uuid.UUID
    amount_kobo: int
    currency: str = "NGN"
    ledger_transaction_id: uuid.UUID
