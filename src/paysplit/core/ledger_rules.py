"""Pure-Python double-entry ledger types, validation, and Section 8.4 posting plans."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from paysplit.core.money import Money


class AccountType(StrEnum):
    """Ledger account types (Section 8.4)."""

    EXTERNAL = "external"
    PENDING_PAYOUT = "pending_payout"
    SALARY = "salary"
    WALLET = "wallet"
    FEES = "fees"


SYSTEM_ACCOUNT_TYPES: frozenset[AccountType] = frozenset(
    {AccountType.EXTERNAL, AccountType.PENDING_PAYOUT, AccountType.FEES}
)
NON_NEGATIVE_ACCOUNT_TYPES: frozenset[AccountType] = frozenset(
    {AccountType.SALARY, AccountType.WALLET}
)


def is_non_negative_account_type(account_type: AccountType | str) -> bool:
    """Return True if the account type forbids negative balances (INV-4)."""
    return AccountType(account_type) in NON_NEGATIVE_ACCOUNT_TYPES


@dataclass(frozen=True, slots=True)
class PostingEntry:
    """Single signed leg of a double-entry ledger transaction."""

    account_id: UUID
    signed_amount: int
    currency: str = "NGN"

    def __post_init__(self) -> None:
        if isinstance(self.signed_amount, bool) or not isinstance(self.signed_amount, int):
            raise TypeError(
                "signed_amount must be an int (not bool or float), "
                f"got {type(self.signed_amount).__name__}"
            )
        if not isinstance(self.currency, str):
            raise TypeError(f"currency must be a str, got {type(self.currency).__name__}")
        normalized = self.currency.strip().upper()
        if len(normalized) != 3 or not normalized.isalpha():
            raise ValueError(f"currency must be a 3-letter ISO code, got {self.currency!r}")
        object.__setattr__(self, "currency", normalized)


def validate_posting_entries(entries: Sequence[PostingEntry]) -> str:
    """Validate double-entry invariants: non-empty, non-zero legs, single currency, sum == 0."""
    if not entries:
        raise ValueError("Posting entries must not be empty.")
    currencies: set[str] = set()
    total = 0
    for entry in entries:
        if entry.signed_amount == 0:
            raise ValueError("Ledger entry signed_amount must be non-zero.")
        currencies.add(entry.currency)
        total += entry.signed_amount
    if len(currencies) != 1:
        raise ValueError(f"All posting entries must share one currency, got {sorted(currencies)}")
    if total != 0:
        raise ValueError(f"Posting entries must sum to zero, got {total}")
    return next(iter(currencies))


@dataclass(frozen=True, slots=True)
class PostingPlan:
    """Validated, deterministic posting plan ready for persistence."""

    event_type: str
    idempotency_key: str
    reference: str
    entries: tuple[PostingEntry, ...]
    currency: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.event_type.strip():
            raise ValueError("event_type must not be empty.")
        if not self.idempotency_key.strip():
            raise ValueError("idempotency_key must not be empty.")
        if not self.reference.strip():
            raise ValueError("reference must not be empty.")
        currency = validate_posting_entries(self.entries)
        object.__setattr__(self, "currency", currency)


def _require_positive_amount(amount: Money) -> int:
    if amount.amount_kobo <= 0:
        raise ValueError(f"Posting amount must be positive, got {amount.amount_kobo}")
    return amount.amount_kobo


def plan_salary_pay_in(
    *,
    external_account_id: UUID,
    salary_account_id: UUID,
    amount: Money,
    provider_reference: str,
) -> PostingPlan:
    """Section 8.4: Salary pay-in confirmed (external -A, user salary +A)."""
    kobo = _require_positive_amount(amount)
    return PostingPlan(
        event_type="salary_pay_in",
        idempotency_key=provider_reference,
        reference=provider_reference,
        entries=(
            PostingEntry(external_account_id, -kobo, amount.currency),
            PostingEntry(salary_account_id, kobo, amount.currency),
        ),
    )


def plan_wallet_allocation(
    *,
    salary_account_id: UUID,
    wallet_account_id: UUID,
    amount: Money,
    execution_item_id: str | UUID,
) -> PostingPlan:
    """Section 8.4: Wallet allocation (user salary -A, wallet +A)."""
    kobo = _require_positive_amount(amount)
    item_key = str(execution_item_id)
    return PostingPlan(
        event_type="wallet_allocation",
        idempotency_key=item_key,
        reference=f"wallet_alloc:{item_key}",
        entries=(
            PostingEntry(salary_account_id, -kobo, amount.currency),
            PostingEntry(wallet_account_id, kobo, amount.currency),
        ),
    )


def plan_transfer_reserve(
    *,
    salary_account_id: UUID,
    pending_payout_account_id: UUID,
    amount: Money,
    transfer_reference: str,
) -> PostingPlan:
    """Section 8.4: Beneficiary transfer initiated (user salary -A, pending_payout +A)."""
    kobo = _require_positive_amount(amount)
    return PostingPlan(
        event_type="transfer_reserve",
        idempotency_key=transfer_reference,
        reference=transfer_reference,
        entries=(
            PostingEntry(salary_account_id, -kobo, amount.currency),
            PostingEntry(pending_payout_account_id, kobo, amount.currency),
        ),
    )


def plan_transfer_settle(
    *,
    pending_payout_account_id: UUID,
    external_account_id: UUID,
    amount: Money,
    transfer_reference: str,
) -> PostingPlan:
    """Section 8.4: Transfer confirmed success (pending_payout -A, external +A)."""
    kobo = _require_positive_amount(amount)
    return PostingPlan(
        event_type="transfer_settle",
        idempotency_key=f"{transfer_reference}:settled",
        reference=f"{transfer_reference}:settled",
        entries=(
            PostingEntry(pending_payout_account_id, -kobo, amount.currency),
            PostingEntry(external_account_id, kobo, amount.currency),
        ),
    )


def plan_transfer_reversal(
    *,
    pending_payout_account_id: UUID,
    salary_account_id: UUID,
    amount: Money,
    transfer_reference: str,
) -> PostingPlan:
    """Section 8.4: Transfer failed or reversed (pending_payout -A, user salary +A)."""
    kobo = _require_positive_amount(amount)
    return PostingPlan(
        event_type="transfer_reversal",
        idempotency_key=f"{transfer_reference}:reversed",
        reference=f"{transfer_reference}:reversed",
        entries=(
            PostingEntry(pending_payout_account_id, -kobo, amount.currency),
            PostingEntry(salary_account_id, kobo, amount.currency),
        ),
    )


def plan_wallet_to_salary(
    *,
    wallet_account_id: UUID,
    salary_account_id: UUID,
    amount: Money,
    transfer_reference: str,
) -> PostingPlan:
    """Section 8.4: Wallet to salary (wallet -A, user salary +A)."""
    kobo = _require_positive_amount(amount)
    return PostingPlan(
        event_type="wallet_to_salary",
        idempotency_key=transfer_reference,
        reference=transfer_reference,
        entries=(
            PostingEntry(wallet_account_id, -kobo, amount.currency),
            PostingEntry(salary_account_id, kobo, amount.currency),
        ),
    )


def plan_transfer_fee(
    *,
    salary_account_id: UUID,
    fees_account_id: UUID,
    amount: Money,
    transfer_reference: str,
) -> PostingPlan:
    """Section 8.4: Transfer fee (user salary -F, fees +F)."""
    kobo = _require_positive_amount(amount)
    return PostingPlan(
        event_type="transfer_fee",
        idempotency_key=f"{transfer_reference}:fee",
        reference=f"{transfer_reference}:fee",
        entries=(
            PostingEntry(salary_account_id, -kobo, amount.currency),
            PostingEntry(fees_account_id, kobo, amount.currency),
        ),
    )


def plan_mirror_reversal(
    *,
    original_entries: Sequence[PostingEntry],
    original_reference: str,
    idempotency_key: str,
    event_type: str = "reversal",
) -> PostingPlan:
    """Build a mirror counter-transaction negating every original entry (E02-REQ-04)."""
    validate_posting_entries(original_entries)
    mirrored = tuple(
        PostingEntry(
            account_id=entry.account_id,
            signed_amount=-entry.signed_amount,
            currency=entry.currency,
        )
        for entry in original_entries
    )
    return PostingPlan(
        event_type=event_type,
        idempotency_key=idempotency_key,
        reference=f"{original_reference}:reversal:{idempotency_key}",
        entries=mirrored,
    )
