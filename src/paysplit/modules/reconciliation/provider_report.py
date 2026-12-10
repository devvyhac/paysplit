"""On-demand comparison of pay-ins and transfers with the payment provider's records (E11-S4).

Read only: nothing here writes, corrects a record or moves money.

Test pay-ins, mock transfers and simulator records exist nowhere at the provider, so their
absence there is not reported. The provider account may be shared with other projects, so a
provider transfer counts as ours only when it carries a PaySplit reference.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from paysplit.adapters.payment.paystack import SIMULATED_REFERENCE_PREFIX
from paysplit.adapters.payment.port import (
    MOCK_TRANSFER_ID_PREFIX,
    PaymentProvider,
    PaymentProviderError,
    ProviderRecord,
)
from paysplit.adapters.payment.simulator import SIMULATOR_PROVIDER
from paysplit.common.logging import get_logger
from paysplit.common.security import mask_identifier
from paysplit.modules.reconciliation.service import find_balance_mismatches
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import BeneficiaryTransfer

logger = get_logger(__name__)

_PROVIDER = "paystack"
_PAY_IN_PREFIX = f"{_PROVIDER}:"
_TEST_PAY_IN_PREFIX = f"{_PAY_IN_PREFIX}{SIMULATED_REFERENCE_PREFIX}"
_TRANSFER_PREFIX = "ps_"
# A webhook or a worker may still be recording something this recent.
_IN_FLIGHT_GRACE = timedelta(minutes=10)
# The provider's clock and ours differ a little around the start of the period.
_CLOCK_MARGIN = timedelta(days=1)
# Local status -> provider statuses that contradict it. A released payout is consistent with
# either "failed" or "reversed": in both the beneficiary does not have the money.
_CONTRADICTIONS = {
    "pending": frozenset({"processing", "success", "failed", "reversed"}),
    "processing": frozenset({"success", "failed", "reversed"}),
    "success": frozenset({"processing", "failed", "reversed"}),
    "failed": frozenset({"processing", "success"}),
    "reversed": frozenset({"processing", "success"}),
}


def _issue(kind: str, reference: str, **values: Any) -> dict[str, Any]:
    empty = dict.fromkeys(
        (
            "record_id",
            "user_id",
            "local_amount_kobo",
            "provider_amount_kobo",
            "local_status",
            "provider_status",
            "account_number_masked",
            "occurred_at",
        )
    )
    return empty | values | {"kind": kind, "reference": reference}


def _fetch(
    listing: Callable[..., list[ProviderRecord]], since: datetime, until: datetime
) -> tuple[dict[str, ProviderRecord] | None, dict[str, str | None]]:
    """The provider's records by reference, or None with why they could not be compared."""
    try:
        records = listing(since=since, until=until)
    except PaymentProviderError as exc:
        if exc.code == "RECONCILIATION_UNSUPPORTED":
            return None, {"status": "not_applicable", "error_code": None}
        logger.warning("Reconciliation could not read provider records: %s", exc.code)
        return None, {"status": "failed", "error_code": exc.code}
    return {r.reference: r for r in records}, {"status": "checked", "error_code": None}


def _compare_pay_ins(
    session: Session,
    remote: dict[str, ProviderRecord] | None,
    *,
    start: datetime,
    end: datetime,
    settled_before: datetime,
    excluded: dict[str, int],
) -> list[dict[str, Any]]:
    issues = []
    local = session.scalars(
        select(SalaryPayment)
        .where(SalaryPayment.paid_at >= start, SalaryPayment.paid_at < end)
        .order_by(SalaryPayment.paid_at, SalaryPayment.id)
    )
    for payment in local:
        if payment.provider == SIMULATOR_PROVIDER:
            excluded["simulator_records"] += 1
            continue
        if payment.provider != _PROVIDER:
            continue
        if payment.funding_provenance == "simulated" or payment.provider_reference.startswith(
            _TEST_PAY_IN_PREFIX
        ):
            excluded["test_pay_ins"] += 1
            continue
        reference = payment.provider_reference.removeprefix(_PAY_IN_PREFIX)
        details: dict[str, Any] = {
            "record_id": payment.id,
            "user_id": payment.user_id,
            "local_amount_kobo": payment.amount_kobo,
            "local_status": payment.status,
            "account_number_masked": mask_identifier(payment.account_number),
            "occurred_at": payment.paid_at,
        }
        if payment.status == "unmatched":
            issues.append(_issue("no_salary_account", reference, **details))
        if remote is None:
            continue
        record = remote.get(reference)
        if record is None:
            if payment.created_at < settled_before:
                issues.append(_issue("missing_at_provider", reference, **details))
        elif record.amount_kobo != payment.amount_kobo:
            issues.append(
                _issue(
                    "amount_mismatch",
                    reference,
                    provider_amount_kobo=record.amount_kobo,
                    provider_status=record.status,
                    **details,
                )
            )
    if remote is None:
        return issues

    candidates = [
        record
        for record in remote.values()
        if record.occurred_at is None
        or (start <= record.occurred_at < end and record.occurred_at < settled_before)
    ]
    known = set(
        session.scalars(
            select(SalaryPayment.provider_reference).where(
                SalaryPayment.provider_reference.in_(
                    [f"{_PAY_IN_PREFIX}{r.reference}" for r in candidates]
                )
            )
        )
    )
    issues.extend(
        _issue(
            "missing_locally",
            record.reference,
            provider_amount_kobo=record.amount_kobo,
            provider_status=record.status,
            account_number_masked=(
                mask_identifier(record.account_number) if record.account_number else None
            ),
            occurred_at=record.occurred_at,
        )
        for record in candidates
        if f"{_PAY_IN_PREFIX}{record.reference}" not in known
    )
    return issues


def _compare_transfers(
    session: Session,
    remote: dict[str, ProviderRecord] | None,
    *,
    start: datetime,
    end: datetime,
    settled_before: datetime,
    app_env: str,
    excluded: dict[str, int],
) -> list[dict[str, Any]]:
    issues = []
    local = session.scalars(
        select(BeneficiaryTransfer)
        .where(BeneficiaryTransfer.created_at >= start, BeneficiaryTransfer.created_at < end)
        .order_by(BeneficiaryTransfer.created_at, BeneficiaryTransfer.id)
    )
    for transfer in local:
        if transfer.provider == SIMULATOR_PROVIDER:
            excluded["simulator_records"] += 1
            continue
        if transfer.provider_environment != app_env:
            excluded["other_environment_transfers"] += 1
            continue
        if remote is None:
            continue
        record = remote.get(transfer.reference)
        mocked = (transfer.provider_transfer_id or "").startswith(MOCK_TRANSFER_ID_PREFIX)
        details: dict[str, Any] = {
            "record_id": transfer.id,
            "user_id": transfer.user_id,
            "local_amount_kobo": transfer.amount_kobo,
            "local_status": transfer.status,
            "occurred_at": transfer.created_at,
        }
        if record is None:
            if mocked:
                excluded["mock_transfers"] += 1
            # A pending payout was never submitted and a failed one need not have arrived.
            elif (
                transfer.status in ("processing", "success", "reversed")
                and transfer.updated_at < settled_before
            ):
                issues.append(_issue("missing_at_provider", transfer.reference, **details))
            continue
        details |= {"provider_amount_kobo": record.amount_kobo, "provider_status": record.status}
        if record.amount_kobo != transfer.amount_kobo:
            issues.append(_issue("amount_mismatch", transfer.reference, **details))
        unfinished = transfer.status in ("pending", "processing") or record.status == "processing"
        if record.status in _CONTRADICTIONS[transfer.status] and (
            not unfinished or transfer.updated_at < settled_before
        ):
            issues.append(_issue("status_mismatch", transfer.reference, **details))
    if remote is None:
        return issues

    known = set(
        session.scalars(
            select(BeneficiaryTransfer.reference).where(
                BeneficiaryTransfer.reference.in_(list(remote))
            )
        )
    )
    for record in remote.values():
        if record.reference in known or (
            record.occurred_at is not None and not start <= record.occurred_at < end
        ):
            continue
        if not record.reference.startswith(_TRANSFER_PREFIX):
            excluded["foreign_provider_transfers"] += 1
            continue
        issues.append(
            _issue(
                "missing_locally",
                record.reference,
                provider_amount_kobo=record.amount_kobo,
                provider_status=record.status,
                occurred_at=record.occurred_at,
            )
        )
    return issues


def build(
    session: Session,
    provider: PaymentProvider,
    *,
    date_from: date,
    date_to: date,
    app_env: str,
) -> dict[str, Any]:
    """The reconciliation report for the UTC days `date_from` to `date_to`, both included.

    The provider is read before the database, so call this with no transaction open.
    """
    now = datetime.now(UTC)
    start = datetime.combine(date_from, time.min, UTC)
    end = datetime.combine(date_to, time.min, UTC) + timedelta(days=1)
    # Up to now, not `end`: a transfer can reach the provider days after we created it.
    pay_ins, pay_in_check = _fetch(provider.list_pay_ins, start - _CLOCK_MARGIN, now)
    transfers, transfer_check = _fetch(provider.list_transfers, start - _CLOCK_MARGIN, now)

    excluded = dict.fromkeys(
        (
            "test_pay_ins",
            "simulator_records",
            "mock_transfers",
            "other_environment_transfers",
            "foreign_provider_transfers",
        ),
        0,
    )
    settled_before = now - _IN_FLIGHT_GRACE
    pay_in_issues = _compare_pay_ins(
        session,
        pay_ins,
        start=start,
        end=end,
        settled_before=settled_before,
        excluded=excluded,
    )
    transfer_issues = _compare_transfers(
        session,
        transfers,
        start=start,
        end=end,
        settled_before=settled_before,
        app_env=app_env,
        excluded=excluded,
    )
    ledger_mismatches = [
        {
            "account_id": m.account_id,
            "account_type": m.account_type,
            "cached_balance_kobo": m.cached_balance,
            "computed_balance_kobo": m.computed_balance,
        }
        for m in find_balance_mismatches(session)
    ]
    return {
        "date_from": date_from,
        "date_to": date_to,
        "generated_at": now,
        "provider": provider.provider_name,
        "pay_in_check": pay_in_check,
        "transfer_check": transfer_check,
        "ledger_mismatches": ledger_mismatches,
        "pay_in_issues": pay_in_issues,
        "transfer_issues": transfer_issues,
        "excluded": excluded,
        "issue_count": len(ledger_mismatches) + len(pay_in_issues) + len(transfer_issues),
    }
