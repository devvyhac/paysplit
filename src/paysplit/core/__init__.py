"""Pure-Python domain core package for PaySplit (AD-1).

This package MUST remain free of FastAPI, SQLAlchemy, Pydantic, or external
provider SDK imports. It is strictly type-checked with `mypy src/paysplit/core`.
"""

from __future__ import annotations

from paysplit.core.ledger_rules import (
    NON_NEGATIVE_ACCOUNT_TYPES,
    SYSTEM_ACCOUNT_TYPES,
    AccountType,
    PostingEntry,
    PostingPlan,
    is_non_negative_account_type,
    plan_mirror_reversal,
    plan_salary_pay_in,
    plan_transfer_fee,
    plan_transfer_reserve,
    plan_transfer_reversal,
    plan_transfer_settle,
    plan_wallet_allocation,
    plan_wallet_to_salary,
    validate_posting_entries,
)
from paysplit.core.money import Money

__all__ = [
    "AccountType",
    "Money",
    "NON_NEGATIVE_ACCOUNT_TYPES",
    "PostingEntry",
    "PostingPlan",
    "SYSTEM_ACCOUNT_TYPES",
    "is_non_negative_account_type",
    "plan_mirror_reversal",
    "plan_salary_pay_in",
    "plan_transfer_fee",
    "plan_transfer_reserve",
    "plan_transfer_reversal",
    "plan_transfer_settle",
    "plan_wallet_allocation",
    "plan_wallet_to_salary",
    "validate_posting_entries",
]
