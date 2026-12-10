"""Read-only admin views. Names, emails, phones and identifiers are masked here."""

from __future__ import annotations

import ipaddress
import re
from datetime import UTC, date, datetime, time
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.orm import Session

from paysplit.common.errors import NotFoundError
from paysplit.common.logging import scrub_string, scrub_value
from paysplit.common.pagination import decode_cursor, encode_cursor
from paysplit.common.security import mask_identifier, mask_name
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.salary.service import executions_by_payment
from paysplit.modules.splits import service as split_service
from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecution
from paysplit.modules.users.models import UserProfile
from paysplit.modules.wallets.models import Wallet
from paysplit.worker import mask_email


def _page(
    session: Session, stmt: Any, model: Any, *, limit: int, cursor: str | None
) -> tuple[list[Any], str | None]:
    """Newest-first keyset page; rows added while paging do not shift later pages."""
    if cursor is not None:
        stmt = stmt.where(tuple_(model.created_at, model.id) < decode_cursor(cursor))
    stmt = stmt.order_by(model.created_at.desc(), model.id.desc()).limit(limit + 1)
    rows = list(session.scalars(stmt))
    page = rows[:limit]
    next_cursor = (
        encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit and page else None
    )
    return page, next_cursor


def _in_dates(stmt: Any, column: Any, date_from: date | None, date_to: date | None) -> Any:
    """Keep rows between two UTC days, both included."""
    if date_from is not None:
        stmt = stmt.where(column >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to is not None:
        stmt = stmt.where(column <= datetime.combine(date_to, time.max, tzinfo=UTC))
    return stmt


def _latest_kyc() -> Any:
    """One row per user: the newest verification, as GET /kyc/status picks it."""
    ranked = select(
        KycVerification.user_id,
        KycVerification.overall_status,
        func.row_number()
        .over(
            partition_by=KycVerification.user_id,
            order_by=(KycVerification.created_at.desc(), KycVerification.id.desc()),
        )
        .label("rank"),
    ).subquery()
    return select(ranked.c.user_id, ranked.c.overall_status).where(ranked.c.rank == 1).subquery()


def _counts(session: Session, column: Any) -> dict[str, int]:
    rows = session.execute(select(column, func.count()).group_by(column))
    return {key: count for key, count in rows}


def overview(session: Session) -> dict[str, Any]:
    latest = _latest_kyc()
    status = func.coalesce(latest.c.overall_status, "not_started")
    kyc = session.execute(
        select(status, func.count())
        .select_from(User)
        .outerjoin(latest, latest.c.user_id == User.id)
        .where(User.role == "user")
        .group_by(status)
    )
    users_by_kyc_status = {key: count for key, count in kyc}
    payments = session.execute(
        select(
            SalaryPayment.funding_provenance,
            SalaryPayment.status,
            func.count(),
            func.sum(SalaryPayment.amount_kobo),
        )
        .group_by(SalaryPayment.funding_provenance, SalaryPayment.status)
        .order_by(SalaryPayment.funding_provenance, SalaryPayment.status)
    )
    return {
        "customers": sum(users_by_kyc_status.values()),
        "customers_by_kyc_status": users_by_kyc_status,
        # Split by provenance so simulated test pay-ins never count as real money.
        "salary_payments": [
            {
                "funding_provenance": provenance,
                "status": state,
                "count": count,
                "amount_kobo": int(amount),
            }
            for provenance, state, count, amount in payments
        ],
        "split_executions_by_status": _counts(session, SplitExecution.status),
        "transfers_by_status": _counts(session, BeneficiaryTransfer.status),
    }


def pay_in_ineligibility(
    user: User,
    kyc: KycVerification | None,
    account: CollectionAccount | None,
    provider_name: str | None,
) -> str | None:
    """Why this user cannot be sent a test pay-in, or None when they can.

    Mirrors `simulator_service.eligible_customers_query`. `provider_name` is None where test
    pay-ins are not allowed at all.
    """
    if provider_name is None:
        return "test_pay_ins_unavailable"
    if user.role != "user":
        return "not_a_customer"
    if user.status != "active":
        return "account_inactive"
    if user.email_verified_at is None:
        return "email_unverified"
    if kyc is None or kyc.overall_status != "approved":
        return "kyc_not_approved"
    if account is None:
        return "no_salary_account"
    if account.status != "active" or account.account_number is None or account.currency != "NGN":
        return "salary_account_not_active"
    if account.provider != provider_name:
        return "salary_account_other_provider"
    return None


def _user_views(
    session: Session, users: list[User], pay_in_provider: str | None
) -> list[dict[str, Any]]:
    ids = [user.id for user in users]
    # Oldest first, so the newest verification wins in the dict.
    verifications = {
        row.user_id: row
        for row in session.scalars(
            select(KycVerification)
            .where(KycVerification.user_id.in_(ids))
            .order_by(KycVerification.created_at, KycVerification.id)
        )
    }
    profiles = {
        row.user_id: row
        for row in session.scalars(select(UserProfile).where(UserProfile.user_id.in_(ids)))
    }
    accounts = {
        row.user_id: row
        for row in session.scalars(
            select(CollectionAccount).where(CollectionAccount.user_id.in_(ids))
        )
    }

    items = []
    for user in users:
        kyc = verifications.get(user.id)
        profile = profiles.get(user.id)
        account = accounts.get(user.id)
        reason = pay_in_ineligibility(user, kyc, account, pay_in_provider)
        items.append(
            {
                "id": user.id,
                "email_masked": mask_email(user.email),
                "first_name": mask_name(user.first_name),
                "last_name": mask_name(user.last_name),
                "role": user.role,
                "status": user.status,
                "email_verified": user.email_verified_at is not None,
                "country": profile.country if profile else None,
                "phone_masked": mask_identifier(profile.phone) if profile else None,
                "kyc_status": kyc.overall_status if kyc else "not_started",
                "kyc_tier": kyc.tier if kyc else "unverified",
                "id_type": kyc.id_type if kyc else None,
                "identifier_masked": (
                    mask_identifier("*******" + kyc.identifier_last4) if kyc else None
                ),
                "salary_account": (
                    {
                        "status": account.status,
                        "bank_name": account.bank_name,
                        "account_number_masked": (
                            mask_identifier(account.account_number)
                            if account.account_number
                            else None
                        ),
                    }
                    if account
                    else None
                ),
                "pay_in_eligible": reason is None,
                "pay_in_ineligible_reason": reason,
                "created_at": user.created_at,
            }
        )
    return items


def _contains(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_users(
    session: Session,
    *,
    search: str | None,
    kyc_status: str | None,
    status: str | None,
    date_from: date | None,
    date_to: date | None,
    pay_in_provider: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    stmt = _in_dates(select(User), User.created_at, date_from, date_to)
    if search:
        pattern = _contains(search.strip())
        stmt = stmt.where(
            or_(
                User.email.ilike(pattern, escape="\\"),
                (User.first_name + " " + User.last_name).ilike(pattern, escape="\\"),
            )
        )
    if status is not None:
        stmt = stmt.where(User.status == status)
    if kyc_status is not None:
        latest = _latest_kyc()
        stmt = stmt.outerjoin(latest, latest.c.user_id == User.id).where(
            func.coalesce(latest.c.overall_status, "not_started") == kyc_status
        )
    users, next_cursor = _page(session, stmt, User, limit=limit, cursor=cursor)
    return {"items": _user_views(session, users, pay_in_provider), "next_cursor": next_cursor}


def _payment_views(session: Session, payments: list[SalaryPayment]) -> list[dict[str, Any]]:
    emails = {
        row.id: row.email
        for row in session.execute(
            select(User.id, User.email).where(User.id.in_([p.user_id for p in payments]))
        )
    }
    executions = executions_by_payment(session, [p.id for p in payments])

    items = []
    for payment in payments:
        execution = executions.get(payment.id)
        email = emails.get(payment.user_id)
        items.append(
            {
                "id": payment.id,
                "user_id": payment.user_id,
                "email_masked": mask_email(email) if email else None,
                "amount_kobo": payment.amount_kobo,
                "currency": payment.currency,
                "status": payment.status,
                "funding_provenance": payment.funding_provenance,
                "provider": payment.provider,
                "provider_reference": payment.provider_reference,
                "account_number_masked": mask_identifier(payment.account_number),
                "split_execution_id": execution.id if execution else None,
                "split_status": execution.status if execution else None,
                "paid_at": payment.paid_at,
                "created_at": payment.created_at,
            }
        )
    return items


def list_salary_payments(
    session: Session,
    *,
    user_id: UUID | None,
    status: str | None,
    funding_provenance: str | None,
    date_from: date | None,
    date_to: date | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    stmt = _in_dates(select(SalaryPayment), SalaryPayment.paid_at, date_from, date_to)
    if user_id is not None:
        stmt = stmt.where(SalaryPayment.user_id == user_id)
    if status is not None:
        stmt = stmt.where(SalaryPayment.status == status)
    if funding_provenance is not None:
        stmt = stmt.where(SalaryPayment.funding_provenance == funding_provenance)
    payments, next_cursor = _page(session, stmt, SalaryPayment, limit=limit, cursor=cursor)
    return {"items": _payment_views(session, payments), "next_cursor": next_cursor}


_RECENT_PAYMENTS = 20


def _run_view(session: Session, execution: SplitExecution, pii_key: str) -> dict[str, Any]:
    """A run as its owner sees it, with beneficiary names masked."""
    detail = split_service.get_execution(
        session, execution_id=execution.id, owner_id=None, pii_encryption_key=pii_key
    )
    for item in detail["items"]:
        if item["destination_type"] == "beneficiary" and item["destination_name"]:
            item["destination_name"] = mask_name(item["destination_name"])
    return {
        **detail["execution"],
        "source": detail["source"],
        "salary_payment_id": detail["salary_payment_id"],
        "currency": detail["currency"],
        "base_amount_kobo": detail["base_amount_kobo"],
        "available_amount_kobo": detail["available_amount_kobo"],
        "remaining_kobo": detail["remaining_kobo"],
        "items": detail["items"],
    }


def user_detail(
    session: Session,
    user_id: UUID,
    *,
    pay_in_provider: str | None,
    pii_encryption_key: str,
    runs_limit: int,
    runs_offset: int,
) -> dict[str, Any]:
    """One user with their destinations, rules, salary payments and split runs."""
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError(code="USER_NOT_FOUND", message="User not found.")
    view = _user_views(session, [user], pay_in_provider)[0]

    profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    account = session.scalar(select(CollectionAccount).where(CollectionAccount.user_id == user_id))
    if view["salary_account"] is not None and account is not None:
        view["salary_account"] |= {
            "provider": account.provider,
            "account_name_masked": mask_name(account.account_name)
            if account.account_name
            else None,
            "balance_kobo": ledger_service.get_account_balance(session, account.ledger_account_id),
        }

    # Archived, removed and deleted rows are listed too: history still refers to them.
    wallets = list(
        session.scalars(
            select(Wallet).where(Wallet.user_id == user_id).order_by(Wallet.created_at, Wallet.id)
        )
    )
    beneficiaries = list(
        session.scalars(
            select(Beneficiary)
            .where(Beneficiary.user_id == user_id)
            .order_by(Beneficiary.created_at, Beneficiary.id)
        )
    )
    rules = list(
        session.scalars(
            select(SplitRule)
            .where(SplitRule.user_id == user_id)
            .order_by(SplitRule.priority, SplitRule.created_at, SplitRule.id)
        )
    )
    names: dict[UUID | None, str] = {}
    for wallet in wallets:
        names[wallet.id] = wallet.name
    for beneficiary in beneficiaries:
        # A beneficiary is usually named after the person being paid.
        names[beneficiary.id] = mask_name(beneficiary.name)

    owned_payments = SalaryPayment.user_id == user_id
    payments = list(
        session.scalars(
            select(SalaryPayment)
            .where(owned_payments)
            .order_by(SalaryPayment.paid_at.desc(), SalaryPayment.id)
            .limit(_RECENT_PAYMENTS)
        )
    )
    owned_runs = SplitExecution.user_id == user_id
    runs = list(
        session.scalars(
            select(SplitExecution)
            .where(owned_runs)
            .order_by(SplitExecution.created_at.desc(), SplitExecution.id)
            .limit(runs_limit)
            .offset(runs_offset)
        )
    )
    return view | {
        "expected_salary_day": profile.expected_salary_day if profile else None,
        "wallets": [
            {
                "id": wallet.id,
                "name": wallet.name,
                "category": wallet.category,
                "currency": wallet.currency,
                "balance_kobo": ledger_service.get_account_balance(
                    session, wallet.ledger_account_id
                ),
                "archived_at": wallet.archived_at,
                "created_at": wallet.created_at,
            }
            for wallet in wallets
        ],
        "beneficiaries": [
            {
                "id": beneficiary.id,
                "name_masked": mask_name(beneficiary.name),
                "category": beneficiary.category,
                "bank_name": beneficiary.bank_name,
                "account_name_masked": mask_name(beneficiary.account_name),
                "account_number_masked": mask_identifier("******" + beneficiary.account_last4),
                "removed_at": beneficiary.removed_at,
                "created_at": beneficiary.created_at,
            }
            for beneficiary in beneficiaries
        ],
        "rules": [
            {
                "id": rule.id,
                "name": rule.name,
                "destination_type": rule.destination_type,
                "destination_id": rule.wallet_id or rule.beneficiary_id,
                "destination_name": names.get(rule.wallet_id or rule.beneficiary_id),
                "method": rule.method,
                "value": str(rule.value),
                "priority": rule.priority,
                "status": rule.status,
                "created_at": rule.created_at,
            }
            for rule in rules
        ],
        "salary_payments": {
            "total": session.scalar(
                select(func.count()).select_from(SalaryPayment).where(owned_payments)
            ),
            "items": _payment_views(session, payments),
        },
        "split_executions": {
            "total": session.scalar(
                select(func.count()).select_from(SplitExecution).where(owned_runs)
            ),
            "limit": runs_limit,
            "offset": runs_offset,
            "items": [_run_view(session, run, pii_encryption_key) for run in runs],
        },
    }


def _mask_ip(value: str | None) -> str | None:
    """Keep the network part only."""
    if value is None:
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return "***"
    prefix = 24 if address.version == 4 else 48
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


# 11-digit numbers are already redacted by `scrub_string`.
_ACCOUNT_NUMBER = re.compile(r"(?<!\d)\d{10}(?!\d)")


def _mask_text(value: str) -> str:
    return _ACCOUNT_NUMBER.sub(lambda match: mask_identifier(match[0]), scrub_string(value))


def _mask_metadata(value: Any, key: str = "") -> Any:
    """Mask names and bare account numbers, which the write-time scrubber lets through."""
    if isinstance(value, dict):
        return {k: _mask_metadata(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_metadata(item, key) for item in value]
    if isinstance(value, str):
        if "name" in key.lower() and key != "bank_name":
            return mask_name(value)
        return _mask_text(value)
    return value


def list_audit_logs(
    session: Session,
    *,
    action: str | None,
    actor_user_id: UUID | None,
    target_type: str | None,
    target_id: str | None,
    date_from: date | None,
    date_to: date | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    stmt = _in_dates(select(AuditLog), AuditLog.created_at, date_from, date_to)
    for column, value in (
        (AuditLog.action, action),
        (AuditLog.actor_user_id, actor_user_id),
        (AuditLog.target_type, target_type),
        (AuditLog.target_id, target_id),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    entries, next_cursor = _page(session, stmt, AuditLog, limit=limit, cursor=cursor)
    items = [
        {
            "id": entry.id,
            "created_at": entry.created_at,
            "actor_user_id": entry.actor_user_id,
            "actor_role": entry.actor_role,
            "action": entry.action,
            "target_type": entry.target_type,
            "target_id": _mask_text(entry.target_id) if entry.target_id else None,
            "ip_address_masked": _mask_ip(entry.ip_address),
            "request_id": entry.request_id,
            # Scrubbed on write too; again here for rows written any other way.
            "metadata": _mask_metadata(scrub_value(entry.metadata_json)),
        }
        for entry in entries
    ]
    return {"items": items, "next_cursor": next_cursor}
