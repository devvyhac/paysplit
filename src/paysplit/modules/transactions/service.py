"""Unified transaction history, details, receipts and statements (FR-22, FR-23).

Transactions are a read model over the authoritative records: confirmed salary payments,
wallet allocations from split runs, every attempt at a beneficiary transfer, and wallet-to-salary
movements. Skipped rules move no money and are not transactions.

``retrying`` is a label derived here, never stored: an unfinished transfer that sends an earlier
failed or reversed payout again. The category is the wallet's or beneficiary's when the money
moved; records made before it was stored show the current one.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import String, case, cast, exists, func, literal, null, select, union_all
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session, aliased

from paysplit.common.errors import BadRequestError, ConflictError, NotFoundError
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import (
    AWAITING_APPROVAL_REASON,
    BeneficiaryTransfer,
    SplitExecution,
    SplitExecutionItem,
    TransferAttempt,
    WalletSalaryRequest,
)
from paysplit.modules.splits.transfers import sent_account
from paysplit.modules.transactions.pdf import render_text_pdf
from paysplit.modules.wallets.models import Wallet

TYPES = ("salary_received", "wallet_allocation", "beneficiary_transfer", "wallet_to_salary")
STATUSES = ("pending", "processing", "retrying", "success", "failed", "reversed")
# Not finished: the money has left the salary account but the outcome is not known yet.
UNFINISHED_STATUSES = ("pending", "processing", "retrying")
MAX_STATEMENT_ROWS = 10_000
MAX_STATEMENT_DAYS = 366

_KIND_BY_TYPE = {
    "salary_received": "salary",
    "wallet_allocation": "allocation",
    "beneficiary_transfer": "transfer",
    "wallet_to_salary": "walletmove",
}
_TYPE_BY_KIND = {v: k for k, v in _KIND_BY_TYPE.items()}
_UNCERTAIN_NOTE = (
    "This payment is awaiting confirmation from the payment provider. "
    "It has not failed and will update automatically."
)
_AWAITING_APPROVAL_NOTE = (
    "This transfer is waiting for approval at the payment provider and has not been sent yet. "
    "The amount stays reserved until the provider confirms or rejects it."
)


def _null_uuid() -> Any:
    return cast(null(), PG_UUID(as_uuid=True))


def _union(user_id: UUID) -> Any:
    """One row per transaction with the columns needed for filtering, sorting and listing."""
    salary = select(
        literal("salary").label("kind"),
        SalaryPayment.id.label("rid"),
        literal("salary_received").label("type"),
        SalaryPayment.provider_reference.label("reference"),
        literal("success").label("status"),
        SalaryPayment.amount_kobo.label("amount_kobo"),
        SalaryPayment.paid_at.label("occurred_at"),
        _null_uuid().label("wallet_id"),
        _null_uuid().label("beneficiary_id"),
        literal("").label("name"),
        _null_uuid().label("item_id"),
        cast(null(), String).label("category"),
    ).where(SalaryPayment.user_id == user_id, SalaryPayment.status == "credited")

    # Names come from the snapshot stored with the run, so a later rename leaves history alone.
    item_base = (
        select(
            SplitExecutionItem.id.label("item_id"),
            SplitExecutionItem.allocated_kobo.label("amount_kobo"),
            SplitExecutionItem.destination_snapshot["name"].as_string().label("name"),
        )
        .join(SplitExecution, SplitExecution.id == SplitExecutionItem.execution_id)
        .where(SplitExecution.user_id == user_id, SplitExecutionItem.status != "skipped")
    )
    snapshot_category = SplitExecutionItem.destination_snapshot["category"].as_string()
    allocation = item_base.add_columns(
        func.coalesce(snapshot_category, Wallet.category).label("category"),
        SplitExecutionItem.id.label("rid"),
        literal("allocation").label("kind"),
        literal("wallet_allocation").label("type"),
        (literal("wallet_alloc:") + cast(SplitExecutionItem.id, String)).label("reference"),
        SplitExecutionItem.status.label("status"),
        SplitExecutionItem.created_at.label("occurred_at"),
        SplitExecutionItem.destination_id.label("wallet_id"),
        _null_uuid().label("beneficiary_id"),
    )
    allocation = allocation.outerjoin(Wallet, Wallet.id == SplitExecutionItem.destination_id).where(
        SplitExecutionItem.destination_type == "wallet"
    )
    # Another attempt for the same item can only be a failed one: at most one is ever live.
    earlier = aliased(BeneficiaryTransfer)
    is_retry = (
        exists()
        .where(
            earlier.execution_item_id == BeneficiaryTransfer.execution_item_id,
            earlier.id != BeneficiaryTransfer.id,
            earlier.status.in_(("failed", "reversed")),
        )
        .correlate(BeneficiaryTransfer)
    )
    transfer_status = case(
        (BeneficiaryTransfer.status.in_(("pending", "processing")) & is_retry, "retrying"),
        else_=func.coalesce(BeneficiaryTransfer.status, SplitExecutionItem.status),
    )
    # One row per transfer attempt, so a failed payout stays listed after it is retried.
    transfer = (
        item_base.add_columns(
            func.coalesce(BeneficiaryTransfer.id, SplitExecutionItem.id).label("rid"),
            literal("transfer").label("kind"),
            literal("beneficiary_transfer").label("type"),
            func.coalesce(
                BeneficiaryTransfer.reference,
                literal("transfer:") + cast(SplitExecutionItem.id, String),
            ).label("reference"),
            transfer_status.label("status"),
            func.coalesce(snapshot_category, Beneficiary.category).label("category"),
            func.coalesce(BeneficiaryTransfer.reserved_at, SplitExecutionItem.created_at).label(
                "occurred_at"
            ),
            _null_uuid().label("wallet_id"),
            SplitExecutionItem.destination_id.label("beneficiary_id"),
        )
        .outerjoin(
            BeneficiaryTransfer, BeneficiaryTransfer.execution_item_id == SplitExecutionItem.id
        )
        .outerjoin(Beneficiary, Beneficiary.id == SplitExecutionItem.destination_id)
        .where(SplitExecutionItem.destination_type == "beneficiary")
    )
    move = (
        select(
            literal("walletmove").label("kind"),
            WalletSalaryRequest.id.label("rid"),
            literal("wallet_to_salary").label("type"),
            LedgerTransaction.reference.label("reference"),
            literal("success").label("status"),
            WalletSalaryRequest.amount_kobo.label("amount_kobo"),
            LedgerTransaction.created_at.label("occurred_at"),
            WalletSalaryRequest.wallet_id.label("wallet_id"),
            _null_uuid().label("beneficiary_id"),
            # Moves made before the name was stored with the posting show the current one.
            func.coalesce(
                LedgerTransaction.metadata_json["wallet_name"].as_string(), Wallet.name
            ).label("name"),
            _null_uuid().label("item_id"),
            func.coalesce(
                LedgerTransaction.metadata_json["wallet_category"].as_string(), Wallet.category
            ).label("category"),
        )
        .join(LedgerTransaction, LedgerTransaction.id == WalletSalaryRequest.ledger_transaction_id)
        .outerjoin(Wallet, Wallet.id == WalletSalaryRequest.wallet_id)
        .where(WalletSalaryRequest.user_id == user_id)
    )
    # Column order must match across the union: normalise by selecting from a labelled subquery.
    parts = [
        select(
            s.c.kind,
            s.c.rid,
            s.c.type,
            s.c.reference,
            s.c.status,
            s.c.amount_kobo,
            s.c.occurred_at,
            s.c.wallet_id,
            s.c.beneficiary_id,
            func.coalesce(func.nullif(s.c.name, ""), "destination").label("name"),
            s.c.item_id,
            s.c.category,
        )  # fmt: skip
        for s in (salary.subquery(), allocation.subquery(), transfer.subquery(), move.subquery())
    ]
    rows = union_all(*parts).subquery("rows")
    description = case(
        (rows.c.kind == "salary", "Salary received"),
        (rows.c.kind == "allocation", literal("Allocation to ") + rows.c.name),
        (rows.c.kind == "transfer", literal("Transfer to ") + rows.c.name),
        else_=literal("Moved from ") + rows.c.name + literal(" to salary account"),
    )
    return select(*rows.c, description.label("description")).subquery("transactions")


def destination_totals(session: Session, *, user_id: UUID) -> dict[tuple[str, UUID], int]:
    """Successful money moved, keyed by (transaction type, wallet or beneficiary id)."""
    union = _union(user_id)
    destination = func.coalesce(union.c.wallet_id, union.c.beneficiary_id)
    rows = session.execute(
        select(union.c.type, destination, func.sum(union.c.amount_kobo))
        .where(union.c.status == "success", destination.is_not(None))
        .group_by(union.c.type, destination)
    )
    return {(kind, destination_id): int(total) for kind, destination_id, total in rows}


def type_totals(session: Session, *, user_id: UUID) -> dict[tuple[str, str], int]:
    """Amounts summed over the transaction history, keyed by (type, status)."""
    union = _union(user_id)
    rows = session.execute(
        select(union.c.type, union.c.status, func.sum(union.c.amount_kobo)).group_by(
            union.c.type, union.c.status
        )
    )
    return {(kind, status): int(total) for kind, status, total in rows}


def _filtered(
    user_id: UUID,
    *,
    types: list[str] | None,
    statuses: list[str] | None,
    wallet_id: UUID | None,
    beneficiary_id: UUID | None,
    date_from: date | None,
    date_to: date | None,
    q: str | None,
) -> tuple[Any, Any]:
    union = _union(user_id)
    query = select(union)
    if types:
        query = query.where(union.c.type.in_(types))
    if statuses:
        query = query.where(union.c.status.in_(statuses))
    if wallet_id:
        query = query.where(union.c.wallet_id == wallet_id)
    if beneficiary_id:
        query = query.where(union.c.beneficiary_id == beneficiary_id)
    if date_from:
        query = query.where(union.c.occurred_at >= datetime.combine(date_from, time.min, UTC))
    if date_to:
        query = query.where(
            union.c.occurred_at < datetime.combine(date_to + timedelta(days=1), time.min, UTC)
        )
    if q:
        needle = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(
            union.c.reference.ilike(needle, escape="\\")
            | union.c.description.ilike(needle, escape="\\")
            | union.c.type.ilike(needle, escape="\\")
        )
    return union, query


def _endpoints(row: Any) -> tuple[str, str]:
    """Return (source, destination) for a transaction row."""
    if row.kind == "salary":
        return "Employer payment", "Salary account"
    if row.kind == "walletmove":
        return row.name, "Salary account"
    return "Salary account", row.name


def _summary(row: Any) -> dict[str, Any]:
    source, destination = _endpoints(row)
    return {
        "id": f"{row.kind}-{row.rid}",
        "type": row.type,
        "reference": row.reference,
        "description": row.description,
        "source": source,
        "destination": destination,
        "status": row.status,
        "amount_kobo": row.amount_kobo,
        "currency": "NGN",
        "occurred_at": row.occurred_at,
        "wallet_id": row.wallet_id,
        "beneficiary_id": row.beneficiary_id,
        "category": row.category,
        "receipt_available": row.status == "success",
    }


def list_transactions(
    session: Session,
    *,
    user_id: UUID,
    types: list[str] | None = None,
    statuses: list[str] | None = None,
    wallet_id: UUID | None = None,
    beneficiary_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    _check_range(date_from, date_to)
    union, query = _filtered(
        user_id,
        types=types,
        statuses=statuses,
        wallet_id=wallet_id,
        beneficiary_id=beneficiary_id,
        date_from=date_from,
        date_to=date_to,
        q=q,
    )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.execute(
        query.order_by(union.c.occurred_at.desc(), union.c.rid).limit(limit).offset(offset)
    ).all()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_summary(r) for r in rows],
    }


def all_transactions(session: Session, *, user_id: UUID) -> list[dict[str, Any]]:
    """Every transaction the caller owns, oldest first (data export)."""
    union = _union(user_id)
    rows = session.execute(select(union).order_by(union.c.occurred_at, union.c.rid)).all()
    return [_summary(r) for r in rows]


def _check_range(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_from > date_to:
        raise BadRequestError(code="INVALID_DATE_RANGE", message="from must not be after to.")


def _parse_id(transaction_id: str) -> tuple[str, UUID]:
    kind, _, raw = transaction_id.partition("-")
    try:
        if kind not in _TYPE_BY_KIND:
            raise ValueError
        return kind, UUID(raw)
    except ValueError:
        raise NotFoundError(
            code="TRANSACTION_NOT_FOUND", message="Transaction not found."
        ) from None


def get_transaction(
    session: Session,
    *,
    user_id: UUID,
    transaction_id: str,
    pii_encryption_key: str | None = None,
) -> dict[str, Any]:
    """Full detail for one of the caller's transactions; other users' ids return 404.

    A transfer's id names one attempt. The run item's id, used by older links, opens the newest.
    """
    kind, rid = _parse_id(transaction_id)
    union = _union(user_id)
    of_kind = select(union).where(union.c.kind == kind)
    row = session.execute(of_kind.where(union.c.rid == rid)).first()
    if row is None and kind == "transfer":
        row = session.execute(
            of_kind.where(union.c.item_id == rid).order_by(union.c.occurred_at.desc()).limit(1)
        ).first()
    if row is None:
        raise NotFoundError(code="TRANSACTION_NOT_FOUND", message="Transaction not found.")
    detail = _summary(row)
    detail.update(
        provider_reference=None,
        execution_id=None,
        rule=None,
        fees_kobo=0,
        failure_reason=None,
        status_note=None,
        destination_account=None,
    )
    item = None
    if kind in ("allocation", "transfer"):
        item = session.get(SplitExecutionItem, row.item_id)
        assert item is not None
        detail["execution_id"] = item.execution_id
        detail["rule"] = {"id": item.rule_id, **item.rule_snapshot}
    if kind == "salary":
        payment = session.get(SalaryPayment, row.rid)
        assert payment is not None
        detail["provider_reference"] = payment.provider_reference
    if kind == "transfer":
        _transfer_detail(session, detail, row.rid, pii_encryption_key)
    if row.status in UNFINISHED_STATUSES:
        awaiting = item is not None and item.reason == AWAITING_APPROVAL_REASON
        detail["status_note"] = _AWAITING_APPROVAL_NOTE if awaiting else _UNCERTAIN_NOTE
    detail["receipt_available"] = row.status == "success"
    return detail


def _transfer_detail(
    session: Session,
    detail: dict[str, Any],
    transfer_id: UUID,
    pii_encryption_key: str | None,
) -> None:
    transfer = session.get(BeneficiaryTransfer, transfer_id)
    if transfer is None:
        return
    detail["provider_reference"] = transfer.provider_transfer_id
    # No fee schedule is approved for v1, so fees_kobo stays 0 until transfer_fee postings exist.
    # Where this attempt was actually sent, not where the beneficiary points today.
    detail["destination_account"] = sent_account(transfer, pii_encryption_key)
    if transfer.status in ("failed", "reversed"):
        attempt = session.scalar(
            select(TransferAttempt)
            .where(TransferAttempt.transfer_id == transfer.id, TransferAttempt.outcome == "failed")
            .order_by(TransferAttempt.created_at.desc())
            .limit(1)
        )
        detail["failure_reason"] = (attempt.detail if attempt else None) or (
            "The transfer could not be completed. The amount was returned to your salary account."
            if transfer.status == "reversed"
            else "The transfer could not be completed."
        )


def _fmt_naira(kobo: int) -> str:
    return f"NGN {kobo // 100:,}.{kobo % 100:02d}"


def _fmt_dt(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def receipt_pdf(
    session: Session,
    *,
    user_id: UUID,
    transaction_id: str,
    pii_encryption_key: str | None = None,
) -> tuple[bytes, str]:
    """Render a receipt from the authoritative record; only successful transactions have one."""
    detail = get_transaction(
        session,
        user_id=user_id,
        transaction_id=transaction_id,
        pii_encryption_key=pii_encryption_key,
    )
    if detail["status"] != "success":
        raise ConflictError(
            code="RECEIPT_NOT_AVAILABLE",
            message="A receipt is only available for successful transactions.",
        )
    lines = [
        f"Transaction reference: {detail['reference']}",
        f"Type: {detail['type'].replace('_', ' ')}",
        f"Description: {detail['description']}",
        f"Amount: {_fmt_naira(detail['amount_kobo'])}",
        f"Status: {detail['status']}",
        f"Date: {_fmt_dt(detail['occurred_at'])}",
        f"From: {detail['source']}",
        f"To: {detail['destination']}",
    ]
    account = detail["destination_account"]
    if account:
        lines.append(
            f"Beneficiary account: {account['account_name']}, {account['bank_name']}, "
            f"****{account['account_last4']}"
        )
    if detail["provider_reference"]:
        lines.append(f"Provider reference: {detail['provider_reference']}")
    lines.append(f"Fees: {_fmt_naira(detail['fees_kobo'])}")
    return render_text_pdf("PaySplit Receipt", lines), f"receipt-{detail['reference']}.pdf"


def _statement_rows(
    session: Session, *, user_id: UUID, date_from: date, date_to: date
) -> list[dict[str, Any]]:
    _check_range(date_from, date_to)
    if (date_to - date_from).days >= MAX_STATEMENT_DAYS:
        raise BadRequestError(
            code="STATEMENT_PERIOD_TOO_LARGE",
            message=f"Statements cover at most {MAX_STATEMENT_DAYS} days.",
        )
    union, query = _filtered(
        user_id, types=None, statuses=None, wallet_id=None, beneficiary_id=None,
        date_from=date_from, date_to=date_to, q=None,
    )  # fmt: skip
    rows = session.execute(
        query.order_by(union.c.occurred_at.asc(), union.c.rid).limit(MAX_STATEMENT_ROWS + 1)
    ).all()
    if len(rows) > MAX_STATEMENT_ROWS:
        raise BadRequestError(
            code="STATEMENT_PERIOD_TOO_LARGE", message="Select a shorter statement period."
        )
    return [_summary(r) for r in rows]


def statement_totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Totals over successful rows only, so they reconcile with the listed records."""

    def total(kind: str) -> int:
        return sum(r["amount_kobo"] for r in rows if r["type"] == kind and r["status"] == "success")

    return {
        "salary_received_kobo": total("salary_received"),
        "wallet_allocations_kobo": total("wallet_allocation"),
        "beneficiary_transfers_kobo": total("beneficiary_transfer"),
        "wallet_to_salary_kobo": total("wallet_to_salary"),
        "pending_kobo": sum(r["amount_kobo"] for r in rows if r["status"] in UNFINISHED_STATUSES),
        "transaction_count": len(rows),
    }


def statement_balances(
    session: Session, *, user_id: UUID, date_from: date, date_to: date
) -> dict[str, int]:
    """Opening and closing balances of the salary account and of all wallets, from the ledger.

    A pay-in counts on the date it was paid, which is the date the statement lists it under;
    everything else counts when it was posted. Salary credits and debits are every movement on
    the account, including payouts still processing and money returned by failed ones, so that
    opening + credits - debits == closing.
    """
    start = datetime.combine(date_from, time.min, UTC)
    end = datetime.combine(date_to + timedelta(days=1), time.min, UTC)
    moved_at = func.coalesce(SalaryPayment.paid_at, LedgerTransaction.created_at)
    amount = LedgerEntry.signed_amount
    rows = session.execute(
        select(
            LedgerAccount.account_type,
            func.coalesce(func.sum(amount).filter(moved_at < start), 0),
            func.coalesce(func.sum(amount).filter(moved_at >= start, amount > 0), 0),
            func.coalesce(func.sum(amount).filter(moved_at >= start, amount < 0), 0),
        )
        .select_from(LedgerEntry)
        .join(LedgerAccount, LedgerAccount.id == LedgerEntry.account_id)
        .join(LedgerTransaction, LedgerTransaction.id == LedgerEntry.transaction_id)
        .outerjoin(SalaryPayment, SalaryPayment.ledger_transaction_id == LedgerTransaction.id)
        .where(
            LedgerAccount.user_id == user_id,
            LedgerAccount.account_type.in_(("salary", "wallet")),
            moved_at < end,
        )
        .group_by(LedgerAccount.account_type)
    )
    figures = {
        kind: (int(opening), int(credits), -int(debits)) for kind, opening, credits, debits in rows
    }
    opening, credits, debits = figures.get("salary", (0, 0, 0))
    wallet_opening, wallet_credits, wallet_debits = figures.get("wallet", (0, 0, 0))
    return {
        "opening_salary_balance_kobo": opening,
        "salary_account_credits_kobo": credits,
        "salary_account_debits_kobo": debits,
        "closing_salary_balance_kobo": opening + credits - debits,
        "opening_wallet_balance_kobo": wallet_opening,
        "closing_wallet_balance_kobo": wallet_opening + wallet_credits - wallet_debits,
    }


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    # Neutralise spreadsheet formula injection from user-controlled names.
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def statement_csv(
    session: Session, *, user_id: UUID, date_from: date, date_to: date
) -> tuple[bytes, str]:
    rows = _statement_rows(session, user_id=user_id, date_from=date_from, date_to=date_to)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        ["date", "reference", "type", "description", "source", "destination", "status",
         "amount_kobo", "amount_ngn", "currency", "category"]
    )  # fmt: skip
    for r in rows:
        writer.writerow(
            [
                _fmt_dt(r["occurred_at"]),
                *(_csv_cell(r[k]) for k in ("reference", "type", "description", "source",
                                              "destination", "status")),
                r["amount_kobo"],
                f"{r['amount_kobo'] // 100}.{r['amount_kobo'] % 100:02d}",
                r["currency"],
                _csv_cell(r["category"]),
            ]
        )  # fmt: skip
    writer.writerow([])
    balances = statement_balances(session, user_id=user_id, date_from=date_from, date_to=date_to)
    for key, value in balances.items():
        writer.writerow([f"# {key}", value])
    for key, value in statement_totals(rows).items():
        writer.writerow([f"# total_{key}", value])
    return buffer.getvalue().encode("utf-8"), f"statement-{date_from}-to-{date_to}.csv"


def statement_pdf(
    session: Session, *, user_id: UUID, date_from: date, date_to: date
) -> tuple[bytes, str]:
    rows = _statement_rows(session, user_id=user_id, date_from=date_from, date_to=date_to)
    totals = statement_totals(rows)
    balances = statement_balances(session, user_id=user_id, date_from=date_from, date_to=date_to)
    lines = [f"Period: {date_from} to {date_to}", f"Transactions: {totals['transaction_count']}"]
    lines += [
        f"{label}: {_fmt_naira(balances[key])}"
        for label, key in (
            ("Salary account opening balance", "opening_salary_balance_kobo"),
            ("Money into salary account", "salary_account_credits_kobo"),
            ("Money out of salary account", "salary_account_debits_kobo"),
            ("Salary account closing balance", "closing_salary_balance_kobo"),
            ("Wallets opening balance", "opening_wallet_balance_kobo"),
            ("Wallets closing balance", "closing_wallet_balance_kobo"),
        )
    ]
    lines += [
        "Money in and out includes payouts still processing and returns of failed payouts.",
        "",
        f"Salary received: {_fmt_naira(totals['salary_received_kobo'])}",
        f"Allocated to wallets: {_fmt_naira(totals['wallet_allocations_kobo'])}",
        f"Sent to beneficiaries: {_fmt_naira(totals['beneficiary_transfers_kobo'])}",
        f"Moved back to salary account: {_fmt_naira(totals['wallet_to_salary_kobo'])}",
        f"Pending: {_fmt_naira(totals['pending_kobo'])}",
        "Totals count successful transactions only.",
        "",
    ]
    for r in rows:
        lines.append(
            f"{_fmt_dt(r['occurred_at'])} | {r['description'][:40]} | {r['status']} | "
            f"{_fmt_naira(r['amount_kobo'])} | {r['reference'][:36]}"
        )
    return render_text_pdf("PaySplit Statement", lines), f"statement-{date_from}-to-{date_to}.pdf"
