"""Pure deterministic salary split planner."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID


@dataclass(frozen=True, slots=True)
class SplitRuleInput:
    id: UUID
    name: str
    destination_type: Literal["wallet", "beneficiary"]
    destination_id: UUID
    method: Literal["fixed", "percentage"]
    value: int
    priority: int
    created_at: datetime
    destination_available: bool = True


SkipReason = Literal["destination_unavailable", "zero_amount", "insufficient_funds"]


@dataclass(frozen=True, slots=True)
class SplitDecision:
    rule: SplitRuleInput
    requested_kobo: int
    available_before_kobo: int
    allocated_kobo: int
    status: Literal["allocate", "skipped"]
    reason: SkipReason | None


@dataclass(frozen=True, slots=True)
class SplitPlan:
    items: tuple[SplitDecision, ...]
    remaining_kobo: int


def plan_split(
    base_amount_kobo: int,
    available_amount_kobo: int,
    rules: list[SplitRuleInput] | tuple[SplitRuleInput, ...],
) -> SplitPlan:
    """Plan full-or-skip allocations using original salary as percentage base."""
    if (
        isinstance(base_amount_kobo, bool)
        or not isinstance(base_amount_kobo, int)
        or base_amount_kobo < 0
    ):
        raise ValueError("base_amount_kobo must be a non-negative integer")
    if (
        isinstance(available_amount_kobo, bool)
        or not isinstance(available_amount_kobo, int)
        or available_amount_kobo < 0
    ):
        raise ValueError("available_amount_kobo must be a non-negative integer")
    remaining = available_amount_kobo
    decisions: list[SplitDecision] = []
    for rule in sorted(rules, key=lambda r: (r.priority, r.created_at, r.id.int)):
        requested = (
            rule.value if rule.method == "fixed" else base_amount_kobo * rule.value // 10_000
        )
        reason: SkipReason | None = None
        if not rule.destination_available:
            reason = "destination_unavailable"
        elif requested <= 0:
            reason = "zero_amount"
        elif requested > remaining:
            reason = "insufficient_funds"
        if reason:
            decisions.append(SplitDecision(rule, requested, remaining, 0, "skipped", reason))
        else:
            decisions.append(SplitDecision(rule, requested, remaining, requested, "allocate", None))
            remaining -= requested
    return SplitPlan(tuple(decisions), remaining)
