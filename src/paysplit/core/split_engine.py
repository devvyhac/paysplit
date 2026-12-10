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


LimitReason = Literal["per_transfer_limit", "daily_limit", "monthly_limit"]
SkipReason = Literal["destination_unavailable", "zero_amount", "insufficient_funds"] | LimitReason


@dataclass(frozen=True, slots=True)
class SpendLimits:
    """Tier caps for one run. The daily and monthly figures are what is still unused."""

    per_transfer_cap_kobo: int
    daily_remaining_kobo: int
    monthly_remaining_kobo: int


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
    limits: SpendLimits | None = None,
) -> SplitPlan:
    """Plan full-or-skip allocations using original salary as percentage base.

    A rule that would break a tier limit is skipped like an unaffordable one, so later rules
    still run. Only allocated rules count against the daily and monthly caps.
    """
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
    allocated = 0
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
        elif limits is not None:
            if requested > limits.per_transfer_cap_kobo:
                reason = "per_transfer_limit"
            elif allocated + requested > limits.daily_remaining_kobo:
                reason = "daily_limit"
            elif allocated + requested > limits.monthly_remaining_kobo:
                reason = "monthly_limit"
        if reason:
            decisions.append(SplitDecision(rule, requested, remaining, 0, "skipped", reason))
        else:
            decisions.append(SplitDecision(rule, requested, remaining, requested, "allocate", None))
            remaining -= requested
            allocated += requested
    return SplitPlan(tuple(decisions), remaining)
