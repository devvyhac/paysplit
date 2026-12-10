"""Deterministic split planning and conservation cases."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from paysplit.core.split_engine import SpendLimits, SplitRuleInput, plan_split


def rule(
    identifier: int,
    *,
    priority: int,
    value: int,
    method: str = "fixed",
    available: bool = True,
    created: int = 0,
    destination_type: str = "wallet",
):
    return SplitRuleInput(
        id=UUID(int=identifier),
        name=f"rule-{identifier}",
        destination_type=destination_type,
        destination_id=UUID(int=identifier + 100),
        method=method,
        value=value,
        priority=priority,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=created),
        destination_available=available,
    )


def test_priority_ties_use_creation_then_id_and_continue_after_shortfall():
    result = plan_split(
        1_000,
        500,
        [
            rule(3, priority=1, value=400, created=1),
            rule(2, priority=1, value=200, created=0),
            rule(1, priority=1, value=200, created=0),
            rule(4, priority=2, value=100),
        ],
    )
    assert [item.rule.id.int for item in result.items] == [1, 2, 3, 4]
    assert [item.allocated_kobo for item in result.items] == [200, 200, 0, 100]
    assert result.items[2].reason == "insufficient_funds"
    assert result.remaining_kobo == 0


def test_percentage_uses_original_base_floors_and_remainder_is_retained():
    result = plan_split(
        1_001,
        1_001,
        [
            rule(1, priority=1, value=3_333, method="percentage"),
            rule(2, priority=2, value=3_333, method="percentage"),
        ],
    )
    assert [item.requested_kobo for item in result.items] == [333, 333]
    assert result.remaining_kobo == 335


@pytest.mark.parametrize("base,available", [(-1, 0), (0, -1), (True, 0), (0, 2.5)])
def test_rejects_invalid_money_inputs(base, available):
    with pytest.raises(ValueError):
        plan_split(base, available, [])


def test_destination_and_zero_amount_skips_do_not_consume_balance():
    result = plan_split(
        100,
        50,
        [
            rule(1, priority=1, value=40, available=False),
            rule(2, priority=2, value=0),
            rule(3, priority=3, value=50),
        ],
    )
    assert [d.reason for d in result.items] == ["destination_unavailable", "zero_amount", None]
    assert result.remaining_kobo == 0


@pytest.mark.parametrize(
    ("limits", "reason"),
    [
        (SpendLimits(399, 10_000, 10_000), "per_transfer_limit"),
        (SpendLimits(400, 499, 10_000), "daily_limit"),
        (SpendLimits(400, 10_000, 499), "monthly_limit"),
    ],
)
def test_a_rule_over_a_limit_is_skipped_without_using_it_up(limits, reason):
    result = plan_split(
        1_000,
        1_000,
        [
            rule(1, priority=1, value=100),
            rule(2, priority=2, value=400),
            rule(3, priority=3, value=399),
        ],
        limits,
    )
    assert [item.reason for item in result.items] == [None, reason, None]
    assert [item.allocated_kobo for item in result.items] == [100, 0, 399]
    assert result.remaining_kobo == 501


def test_a_rule_exactly_at_every_limit_is_paid():
    result = plan_split(500, 500, [rule(1, priority=1, value=500)], SpendLimits(500, 500, 500))
    assert result.items[0].allocated_kobo == 500
