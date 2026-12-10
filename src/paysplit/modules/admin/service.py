"""Read-only admin views. Names, emails, phones and identifiers are masked here."""

from __future__ import annotations

import ipaddress
import re
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from paysplit.common.logging import scrub_string, scrub_value
from paysplit.common.pagination import decode_cursor, encode_cursor
from paysplit.common.security import mask_identifier, mask_name
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import (
    BeneficiaryTransfer,
    SplitExecution,
    SplitExecutionPayment,
)
from paysplit.modules.users.models import UserProfile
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


def list_users(
    session: Session,
    *,
    kyc_status: str | None,
    status: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    stmt = select(User)
    if status is not None:
        stmt = stmt.where(User.status == status)
    if kyc_status is not None:
        latest = _latest_kyc()
        stmt = stmt.outerjoin(latest, latest.c.user_id == User.id).where(
            func.coalesce(latest.c.overall_status, "not_started") == kyc_status
        )
    users, next_cursor = _page(session, stmt, User, limit=limit, cursor=cursor)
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
                "created_at": user.created_at,
            }
        )
    return {"items": items, "next_cursor": next_cursor}


def _executions_by_payment(session: Session, payment_ids: list[UUID]) -> dict[UUID, Any]:
    """The run that consumed each payment, for runs of one payment or of several."""
    direct = select(
        SplitExecution.salary_payment_id, SplitExecution.id, SplitExecution.status
    ).where(SplitExecution.salary_payment_id.in_(payment_ids))
    combined = (
        select(SplitExecutionPayment.salary_payment_id, SplitExecution.id, SplitExecution.status)
        .join(SplitExecution, SplitExecution.id == SplitExecutionPayment.execution_id)
        .where(SplitExecutionPayment.salary_payment_id.in_(payment_ids))
    )
    # Only balance runs have no payment, and the filters above never match them.
    return {cast(UUID, row[0]): row for row in session.execute(direct.union(combined))}


def list_salary_payments(
    session: Session,
    *,
    user_id: UUID | None,
    status: str | None,
    funding_provenance: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    stmt = select(SalaryPayment)
    if user_id is not None:
        stmt = stmt.where(SalaryPayment.user_id == user_id)
    if status is not None:
        stmt = stmt.where(SalaryPayment.status == status)
    if funding_provenance is not None:
        stmt = stmt.where(SalaryPayment.funding_provenance == funding_provenance)
    payments, next_cursor = _page(session, stmt, SalaryPayment, limit=limit, cursor=cursor)

    emails = {
        row.id: row.email
        for row in session.execute(
            select(User.id, User.email).where(User.id.in_([p.user_id for p in payments]))
        )
    }
    executions = _executions_by_payment(session, [p.id for p in payments])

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
    return {"items": items, "next_cursor": next_cursor}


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
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    stmt = select(AuditLog)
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
