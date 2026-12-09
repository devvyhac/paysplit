import pytest

from paysplit.core.transfer_state import validate_transfer_transition


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("pending", "processing"),
        ("processing", "processing"),
        ("processing", "success"),
        ("processing", "failed"),
        ("success", "reversed"),
        ("failed", "failed"),
    ],
)
def test_transfer_state_allowed_pairs(current: str, target: str) -> None:
    validate_transfer_transition(current, target, verified=target == "reversed")


@pytest.mark.parametrize(
    ("current", "target"),
    [("success", "processing"), ("failed", "success"), ("pending", "success")],
)
def test_transfer_state_rejects_regression(current: str, target: str) -> None:
    with pytest.raises(ValueError):
        validate_transfer_transition(current, target)


def test_success_reversal_requires_verification() -> None:
    with pytest.raises(ValueError):
        validate_transfer_transition("success", "reversed")
    validate_transfer_transition("success", "reversed", verified=True)
