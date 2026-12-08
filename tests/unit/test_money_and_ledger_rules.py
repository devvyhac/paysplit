"""Unit tests for pure-Python Money, ledger_rules, and INV-13 purity."""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path
from uuid import uuid4

import pytest

from paysplit.core import (
    AccountType,
    Money,
    PostingEntry,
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


def test_money_rejects_float_bool_str_and_negative() -> None:
    with pytest.raises(TypeError):
        Money(10.5, "NGN")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Money(True, "NGN")
    with pytest.raises(TypeError):
        Money("100", "NGN")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Money(-1, "NGN")


def test_money_currency_validation_and_normalization() -> None:
    m = Money(5000, " ngn ")
    assert m.currency == "NGN"
    assert m.amount_kobo == 5000

    with pytest.raises(ValueError):
        Money(100, "NG")
    with pytest.raises(ValueError):
        Money(100, "NG1")
    with pytest.raises(TypeError):
        Money(100, 123)  # type: ignore[arg-type]


def test_money_arithmetic_comparisons_and_immutability() -> None:
    a = Money(500_000, "NGN")
    b = Money(200_000, "NGN")
    assert a + b == Money(700_000, "NGN")
    assert a - b == Money(300_000, "NGN")
    assert b < a
    assert b <= a
    assert a > b
    assert a >= b
    assert Money.zero().is_zero() is True
    assert a.is_zero() is False

    with pytest.raises(ValueError):
        _ = b - a

    usd = Money(100, "USD")
    with pytest.raises(ValueError):
        _ = a + usd
    with pytest.raises(ValueError):
        _ = a - usd
    with pytest.raises(ValueError):
        _ = a < usd

    with pytest.raises(FrozenInstanceError):
        a.amount_kobo = 1  # type: ignore[misc]


def test_money_formatting_and_to_dict() -> None:
    m = Money(500_050, "NGN")
    assert m.format_ngn() == "₦5,000.50"
    assert m.to_dict() == {"amount_kobo": 500_050, "currency": "NGN"}

    with pytest.raises(ValueError):
        Money(100, "USD").format_ngn()


def test_account_type_non_negative_rules() -> None:
    assert is_non_negative_account_type(AccountType.SALARY) is True
    assert is_non_negative_account_type(AccountType.WALLET) is True
    assert is_non_negative_account_type(AccountType.EXTERNAL) is False
    assert is_non_negative_account_type(AccountType.PENDING_PAYOUT) is False
    assert is_non_negative_account_type(AccountType.FEES) is False


def test_validate_posting_entries_rejects_invalid_inputs() -> None:
    acct_a = uuid4()
    acct_b = uuid4()

    with pytest.raises(ValueError, match="empty"):
        validate_posting_entries([])

    with pytest.raises(ValueError, match="non-zero"):
        validate_posting_entries([PostingEntry(acct_a, 0), PostingEntry(acct_b, 0)])

    with pytest.raises(ValueError, match="currency"):
        validate_posting_entries(
            [PostingEntry(acct_a, -500, "NGN"), PostingEntry(acct_b, 500, "USD")]
        )

    with pytest.raises(ValueError, match="sum to zero"):
        validate_posting_entries([PostingEntry(acct_a, -500), PostingEntry(acct_b, 400)])

    assert (
        validate_posting_entries([PostingEntry(acct_a, -500), PostingEntry(acct_b, 500)]) == "NGN"
    )


def test_posting_entry_rejects_bool_and_float() -> None:
    acct = uuid4()
    with pytest.raises(TypeError):
        PostingEntry(acct, True)
    with pytest.raises(TypeError):
        PostingEntry(acct, 10.0)  # type: ignore[arg-type]


def test_section_8_4_posting_plan_builders() -> None:
    ext = uuid4()
    sal = uuid4()
    wal = uuid4()
    pend = uuid4()
    fees = uuid4()
    amount = Money(100_000, "NGN")

    pay_in = plan_salary_pay_in(
        external_account_id=ext,
        salary_account_id=sal,
        amount=amount,
        provider_reference="ps_ref_001",
    )
    assert pay_in.idempotency_key == "ps_ref_001"
    assert pay_in.entries == (
        PostingEntry(ext, -100_000, "NGN"),
        PostingEntry(sal, 100_000, "NGN"),
    )

    alloc = plan_wallet_allocation(
        salary_account_id=sal,
        wallet_account_id=wal,
        amount=amount,
        execution_item_id="exec_item_1",
    )
    assert alloc.idempotency_key == "exec_item_1"
    assert alloc.entries == (
        PostingEntry(sal, -100_000, "NGN"),
        PostingEntry(wal, 100_000, "NGN"),
    )

    reserve = plan_transfer_reserve(
        salary_account_id=sal,
        pending_payout_account_id=pend,
        amount=amount,
        transfer_reference="tr_001",
    )
    assert reserve.idempotency_key == "tr_001"
    assert reserve.entries == (
        PostingEntry(sal, -100_000, "NGN"),
        PostingEntry(pend, 100_000, "NGN"),
    )

    settle = plan_transfer_settle(
        pending_payout_account_id=pend,
        external_account_id=ext,
        amount=amount,
        transfer_reference="tr_001",
    )
    assert settle.idempotency_key == "tr_001:settled"
    assert settle.entries == (
        PostingEntry(pend, -100_000, "NGN"),
        PostingEntry(ext, 100_000, "NGN"),
    )

    rev = plan_transfer_reversal(
        pending_payout_account_id=pend,
        salary_account_id=sal,
        amount=amount,
        transfer_reference="tr_001",
    )
    assert rev.idempotency_key == "tr_001:reversed"
    assert rev.entries == (
        PostingEntry(pend, -100_000, "NGN"),
        PostingEntry(sal, 100_000, "NGN"),
    )

    w2s = plan_wallet_to_salary(
        wallet_account_id=wal,
        salary_account_id=sal,
        amount=amount,
        transfer_reference="w2s_001",
    )
    assert w2s.idempotency_key == "w2s_001"
    assert w2s.entries == (
        PostingEntry(wal, -100_000, "NGN"),
        PostingEntry(sal, 100_000, "NGN"),
    )

    fee = plan_transfer_fee(
        salary_account_id=sal,
        fees_account_id=fees,
        amount=Money(5_000, "NGN"),
        transfer_reference="tr_001",
    )
    assert fee.idempotency_key == "tr_001:fee"
    assert fee.entries == (
        PostingEntry(sal, -5_000, "NGN"),
        PostingEntry(fees, 5_000, "NGN"),
    )

    mirror = plan_mirror_reversal(
        original_entries=pay_in.entries,
        original_reference=pay_in.reference,
        idempotency_key="rev_001",
    )
    assert mirror.idempotency_key == "rev_001"
    assert mirror.entries == (
        PostingEntry(ext, 100_000, "NGN"),
        PostingEntry(sal, -100_000, "NGN"),
    )

    with pytest.raises(ValueError, match="positive"):
        plan_salary_pay_in(
            external_account_id=ext,
            salary_account_id=sal,
            amount=Money.zero(),
            provider_reference="ps_ref_zero",
        )


def test_core_package_has_no_framework_or_sdk_imports_inv_13() -> None:
    forbidden = {"fastapi", "sqlalchemy", "pydantic", "httpx", "resend"}
    core_dir = Path("src/paysplit/core")
    for py_file in core_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden
