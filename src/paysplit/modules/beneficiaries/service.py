"""Beneficiaries CRUD & bank resolution service (E03-REQ-02, E03-REQ-03, AD-2, INV-14)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import NoReturn

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from paysplit.adapters.payment.port import PaymentProvider, PaymentProviderError
from paysplit.common.config import Settings
from paysplit.common.errors import AppError, BadRequestError, NotFoundError
from paysplit.common.pagination import ExistingRuleSummary, decode_cursor, encode_cursor
from paysplit.common.security import decrypt_pii, encrypt_pii, mask_identifier
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.beneficiaries.schemas import (
    BankItemResponse,
    BankListResponse,
    BeneficiaryCreateRequest,
    BeneficiaryListResponse,
    BeneficiaryResolveRequest,
    BeneficiaryResponse,
    BeneficiaryUpdateRequest,
    ResolvedAccountResponse,
)
from paysplit.modules.rules.service import (
    destination_rule_summaries,
    lock_owner,
    pause_rules_for_removed_destination,
)
from paysplit.modules.transactions.service import destination_totals


def _raise_provider_app_error(exc: PaymentProviderError) -> NoReturn:
    raise AppError(
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        details={"retryable": exc.retryable},
    ) from exc


def _to_response(
    beneficiary: Beneficiary,
    *,
    totals: dict[tuple[str, uuid.UUID], int],
    existing_rule: ExistingRuleSummary | None = None,
) -> BeneficiaryResponse:
    masked = mask_identifier(f"000000{beneficiary.account_last4}", visible_digits=4)
    return BeneficiaryResponse(
        id=beneficiary.id,
        name=beneficiary.name,
        category=beneficiary.category,
        bank_code=beneficiary.bank_code,
        bank_name=beneficiary.bank_name,
        account_number_masked=masked,
        account_last4=beneficiary.account_last4,
        account_name=beneficiary.account_name,
        total_sent_kobo=totals.get(("beneficiary_transfer", beneficiary.id), 0),
        narration=beneficiary.narration,
        existing_rule=existing_rule,
        removed_at=beneficiary.removed_at,
        created_at=beneficiary.created_at,
        updated_at=beneficiary.updated_at,
    )


def _get_owned_active_beneficiary(
    session: Session,
    *,
    user_id: uuid.UUID,
    beneficiary_id: uuid.UUID,
    for_update: bool = False,
) -> Beneficiary:
    stmt = select(Beneficiary).where(
        Beneficiary.id == beneficiary_id,
        Beneficiary.user_id == user_id,
        Beneficiary.removed_at.is_(None),
    )
    if for_update:
        stmt = stmt.with_for_update()
    beneficiary = session.scalars(stmt).first()
    if beneficiary is None:
        raise NotFoundError(
            code="BENEFICIARY_NOT_FOUND",
            message="Beneficiary not found.",
        )
    return beneficiary


def list_banks(
    *,
    payment_provider: PaymentProvider,
    country: str = "nigeria",
) -> BankListResponse:
    """List supported banks from PaymentProvider (AD-2: no DB transaction held)."""
    try:
        banks = payment_provider.list_banks(country=country)
    except PaymentProviderError as exc:
        _raise_provider_app_error(exc)
    return BankListResponse(
        banks=[
            BankItemResponse(
                name=b.name,
                code=b.code,
                slug=b.slug,
                currency=b.currency,
                active=b.active,
            )
            for b in banks
        ]
    )


def _bank_name(payment_provider: PaymentProvider, bank_code: str) -> str:
    """The listed name of a bank. A name sent by the client is never stored."""
    for bank in list_banks(payment_provider=payment_provider).banks:
        if bank.code == bank_code:
            return bank.name[:128]
    raise BadRequestError(code="UNKNOWN_BANK", message="Choose a bank from the bank list.")


def resolve_beneficiary_account(
    *,
    payment_provider: PaymentProvider,
    payload: BeneficiaryResolveRequest,
) -> ResolvedAccountResponse:
    """Resolve a bank account number via PaymentProvider outside any DB transaction."""
    try:
        resolved = payment_provider.resolve_account(
            account_number=payload.account_number,
            bank_code=payload.bank_code,
        )
    except PaymentProviderError as exc:
        _raise_provider_app_error(exc)
    return ResolvedAccountResponse(
        account_number=resolved.account_number,
        account_name=resolved.account_name,
        bank_code=resolved.bank_code,
    )


def create_beneficiary(
    session_factory: sessionmaker[Session],
    *,
    payment_provider: PaymentProvider,
    settings: Settings,
    user: User,
    payload: BeneficiaryCreateRequest,
    ip_address: str | None = None,
) -> BeneficiaryResponse:
    """Resolve account outside DB tx, encrypt NUBAN, and persist beneficiary."""
    bank_name = _bank_name(payment_provider, payload.bank_code)
    try:
        resolved = payment_provider.resolve_account(
            account_number=payload.account_number,
            bank_code=payload.bank_code,
        )
    except PaymentProviderError as exc:
        _raise_provider_app_error(exc)

    encrypted = encrypt_pii(payload.account_number, settings.PII_ENCRYPTION_KEY)
    last4 = payload.account_number[-4:]

    with session_factory() as session:
        beneficiary = Beneficiary(
            user_id=user.id,
            name=payload.name,
            category=payload.category,
            bank_code=payload.bank_code,
            bank_name=bank_name,
            account_number_encrypted=encrypted,
            account_last4=last4,
            account_name=resolved.account_name,
            narration=payload.narration,
        )
        session.add(beneficiary)
        session.flush()

        audit_service.record(
            session,
            action="beneficiary.created",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="beneficiary",
            target_id=str(beneficiary.id),
            ip_address=ip_address,
            metadata={
                "category": beneficiary.category,
                "bank_code": beneficiary.bank_code,
                "account_last4": last4,
            },
        )
        session.commit()
        session.refresh(beneficiary)
        return _to_response(beneficiary, totals=destination_totals(session, user_id=user.id))


def list_beneficiaries(
    session: Session,
    *,
    user: User,
    limit: int = 20,
    cursor: str | None = None,
) -> BeneficiaryListResponse:
    """List the authenticated user's non-removed beneficiaries with cursor pagination."""
    stmt = select(Beneficiary).where(
        Beneficiary.user_id == user.id,
        Beneficiary.removed_at.is_(None),
    )
    if cursor is not None:
        cursor_dt, cursor_id = decode_cursor(cursor)
        stmt = stmt.where(tuple_(Beneficiary.created_at, Beneficiary.id) < (cursor_dt, cursor_id))

    stmt = stmt.order_by(Beneficiary.created_at.desc(), Beneficiary.id.desc()).limit(limit + 1)
    rows = list(session.scalars(stmt).all())

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )

    rules = destination_rule_summaries(
        session,
        user.id,
        "beneficiary",
        [row.id for row in page_rows],
    )
    totals = destination_totals(session, user_id=user.id)
    return BeneficiaryListResponse(
        items=[
            _to_response(row, totals=totals, existing_rule=rules.get(row.id)) for row in page_rows
        ],
        next_cursor=next_cursor,
    )


def get_beneficiary(
    session: Session,
    *,
    user: User,
    beneficiary_id: uuid.UUID,
) -> BeneficiaryResponse:
    """Fetch a single owner-scoped non-removed beneficiary."""
    beneficiary = _get_owned_active_beneficiary(
        session,
        user_id=user.id,
        beneficiary_id=beneficiary_id,
    )
    rules = destination_rule_summaries(session, user.id, "beneficiary", [beneficiary.id])
    return _to_response(
        beneficiary,
        totals=destination_totals(session, user_id=user.id),
        existing_rule=rules.get(beneficiary.id),
    )


def update_beneficiary(
    session_factory: sessionmaker[Session],
    *,
    payment_provider: PaymentProvider,
    settings: Settings,
    user: User,
    beneficiary_id: uuid.UUID,
    payload: BeneficiaryUpdateRequest,
    ip_address: str | None = None,
) -> BeneficiaryResponse:
    """Update beneficiary; re-resolve via Paystack if bank_code or account_number changes."""
    with session_factory() as session:
        existing = _get_owned_active_beneficiary(
            session,
            user_id=user.id,
            beneficiary_id=beneficiary_id,
        )
        current_bank_code = existing.bank_code
        current_encrypted = existing.account_number_encrypted

    fields_set = payload.model_fields_set
    target_bank_code = (
        payload.bank_code
        if "bank_code" in fields_set and payload.bank_code is not None
        else current_bank_code
    )
    bank_changed = target_bank_code != current_bank_code
    account_provided = "account_number" in fields_set and payload.account_number is not None

    resolved_account_name: str | None = None
    resolved_bank_name: str | None = None
    new_encrypted: str | None = None
    new_last4: str | None = None

    if bank_changed or account_provided:
        resolved_bank_name = _bank_name(payment_provider, target_bank_code)
        target_account_number = (
            payload.account_number
            if account_provided and payload.account_number is not None
            else decrypt_pii(current_encrypted, settings.PII_ENCRYPTION_KEY)
        )
        try:
            resolved = payment_provider.resolve_account(
                account_number=target_account_number,
                bank_code=target_bank_code,
            )
        except PaymentProviderError as exc:
            _raise_provider_app_error(exc)
        resolved_account_name = resolved.account_name
        if account_provided:
            new_encrypted = encrypt_pii(target_account_number, settings.PII_ENCRYPTION_KEY)
            new_last4 = target_account_number[-4:]

    with session_factory() as session:
        beneficiary = _get_owned_active_beneficiary(
            session,
            user_id=user.id,
            beneficiary_id=beneficiary_id,
            for_update=True,
        )
        if "name" in fields_set and payload.name is not None:
            beneficiary.name = payload.name
        if "category" in fields_set and payload.category is not None:
            beneficiary.category = payload.category
        if "bank_code" in fields_set and payload.bank_code is not None:
            beneficiary.bank_code = payload.bank_code
        if resolved_bank_name is not None:
            beneficiary.bank_name = resolved_bank_name
        if "narration" in fields_set:
            beneficiary.narration = payload.narration
        if new_encrypted is not None and new_last4 is not None:
            beneficiary.account_number_encrypted = new_encrypted
            beneficiary.account_last4 = new_last4
        if resolved_account_name is not None:
            beneficiary.account_name = resolved_account_name

        audit_service.record(
            session,
            action="beneficiary.updated",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="beneficiary",
            target_id=str(beneficiary.id),
            ip_address=ip_address,
            metadata={
                "updated_fields": sorted(fields_set),
                "re_resolved": bank_changed or account_provided,
                "account_last4": beneficiary.account_last4,
            },
        )
        session.commit()
        session.refresh(beneficiary)
        rules = destination_rule_summaries(session, user.id, "beneficiary", [beneficiary.id])
        return _to_response(
            beneficiary,
            totals=destination_totals(session, user_id=user.id),
            existing_rule=rules.get(beneficiary.id),
        )


def remove_beneficiary(
    session: Session,
    *,
    user: User,
    beneficiary_id: uuid.UUID,
    ip_address: str | None = None,
) -> BeneficiaryResponse:
    """Soft-remove an owner-scoped beneficiary and pause the rule that pays it."""
    lock_owner(session, user.id)
    beneficiary = _get_owned_active_beneficiary(
        session,
        user_id=user.id,
        beneficiary_id=beneficiary_id,
        for_update=True,
    )
    beneficiary.removed_at = datetime.now(UTC)
    pause_rules_for_removed_destination(
        session, user, "beneficiary", beneficiary.id, ip_address=ip_address
    )
    audit_service.record(
        session,
        action="beneficiary.removed",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="beneficiary",
        target_id=str(beneficiary.id),
        ip_address=ip_address,
        metadata={"account_last4": beneficiary.account_last4},
    )
    session.commit()
    session.refresh(beneficiary)
    return _to_response(beneficiary, totals=destination_totals(session, user_id=user.id))
