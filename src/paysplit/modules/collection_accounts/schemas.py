"""Pydantic schemas for /api/v1/salary-account endpoints (E02-REQ-05, AD-10)."""

from __future__ import annotations

import uuid
from datetime import datetime

from paysplit.common.schemas import BaseResponse


class SalaryBalanceResponse(BaseResponse):
    """Ledger-backed salary balance in integer minor units (kobo)."""

    ledger_account_id: uuid.UUID
    currency: str
    balance_kobo: int


class SalaryAccountResponse(BaseResponse):
    """Salary Collection Account details including full virtual NUBAN for employer transfers."""

    id: uuid.UUID
    status: str
    provider: str
    account_number: str | None = None
    bank_name: str | None = None
    account_name: str | None = None
    currency: str
    ledger_account_id: uuid.UUID
    last_error: str | None = None
    # POST /salary-account will try again: the last attempt failed or was abandoned.
    retry_allowed: bool = False
    created_at: datetime
    updated_at: datetime
