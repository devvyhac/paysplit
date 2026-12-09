"""Property tests for the split planner (INV-1, INV-10, INV-11, INV-12)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from hypothesis import given
from hypothesis import strategies as st

from paysplit.core.split_engine import SplitRuleInput, plan_split

BASIS = 10_000

# Small amounts make exact fits, shortfalls and floor-to-zero common; large ones
# go past the range where float arithmetic is exact.
amounts = st.integers(0, 50) | st.integers(0, 10**7) | st.integers(0, 2**63 - 1)


@st.composite
def rule_lists(draw: st.DrawFn) -> list[SplitRuleInput]:
    ids = draw(st.lists(st.integers(1, 2**128 - 1), unique=True, max_size=8))
    rules = []
    for identifier in ids:
        method = draw(st.sampled_from(["fixed", "percentage"]))
        rules.append(
            SplitRuleInput(
                id=UUID(int=identifier),
                name="rule",
                destination_type=draw(st.sampled_from(["wallet", "beneficiary"])),
                destination_id=UUID(int=identifier),
                method=method,
                value=draw(amounts if method == "fixed" else st.integers(0, BASIS)),
                # Narrow ranges so that priority and creation-time ties happen.
                priority=draw(st.integers(1, 3) | st.integers(1, 10)),
                created_at=datetime(2026, 1, 1, tzinfo=UTC)
                + timedelta(seconds=draw(st.integers(0, 2))),
                destination_available=draw(st.sampled_from([True, True, True, False])),
            )
        )
    return rules


def order_key(rule: SplitRuleInput) -> tuple[int, datetime, int]:
    return (rule.priority, rule.created_at, rule.id.int)


@given(base=amounts, available=amounts, rules=rule_lists())
def test_allocations_plus_remaining_equal_available(base, available, rules):
    plan = plan_split(base, available, rules)

    assert sum(d.allocated_kobo for d in plan.items) + plan.remaining_kobo == available
    assert type(plan.remaining_kobo) is int
    assert plan.remaining_kobo >= 0
    for d in plan.items:
        assert type(d.requested_kobo) is int
        assert type(d.allocated_kobo) is int
        assert d.allocated_kobo >= 0


@given(base=amounts, available=amounts, rules=rule_lists())
def test_requests_use_the_original_base_and_integer_floor(base, available, rules):
    for d in plan_split(base, available, rules).items:
        if d.rule.method == "fixed":
            assert d.requested_kobo == d.rule.value
        else:
            # requested == floor(base * bp / 10000), whatever earlier rules took.
            exact = base * d.rule.value
            assert d.requested_kobo * BASIS <= exact < (d.requested_kobo + 1) * BASIS


@given(base=amounts, available=amounts, rules=rule_lists())
def test_rules_allocate_all_or_nothing(base, available, rules):
    for d in plan_split(base, available, rules).items:
        if not d.rule.destination_available:
            reason = "destination_unavailable"
        elif d.requested_kobo == 0:
            reason = "zero_amount"
        elif d.requested_kobo > d.available_before_kobo:
            reason = "insufficient_funds"
        else:
            reason = None
        assert d.reason == reason
        assert d.status == ("skipped" if reason else "allocate")
        assert d.allocated_kobo == (0 if reason else d.requested_kobo)


@given(base=amounts, available=amounts, rules=rule_lists(), data=st.data())
def test_rules_are_served_in_priority_order(base, available, rules, data):
    plan = plan_split(base, available, rules)

    assert [d.rule for d in plan.items] == sorted(rules, key=order_key)
    # Each rule sees exactly what the rules ahead of it left.
    remaining = available
    for d in plan.items:
        assert d.available_before_kobo == remaining
        remaining -= d.allocated_kobo
    assert plan_split(base, available, data.draw(st.permutations(rules))) == plan


@given(base=amounts, available=amounts, rules=rule_lists(), data=st.data())
def test_lower_priority_rules_never_change_higher_priority_outcomes(base, available, rules, data):
    ordered = sorted(rules, key=order_key)
    cut = data.draw(st.integers(0, len(ordered)))

    full = plan_split(base, available, ordered)

    assert full.items[:cut] == plan_split(base, available, ordered[:cut]).items
