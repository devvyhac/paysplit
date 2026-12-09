"""Owner-scoped split rule configuration and lifecycle."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paysplit.common.errors import ConflictError, NotFoundError
from paysplit.common.pagination import ExistingRuleSummary
from paysplit.core.kyc_types import RestrictedActionKind
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.kyc.service import assert_kyc_approved
from paysplit.modules.rules.models import BENEFICIARY_UNIQUE, WALLET_UNIQUE, SplitRule
from paysplit.modules.rules.schemas import (
    DestinationType,
    SplitRuleCreateRequest,
    SplitRuleResponse,
    SplitRuleUpdateRequest,
)
from paysplit.modules.wallets.models import Wallet

Transition = Literal["activate", "pause", "resume"]


def _live_rules(user_id: uuid.UUID) -> Select[tuple[SplitRule]]:
    return select(SplitRule).where(SplitRule.user_id == user_id, SplitRule.status != "deleted")


def _get_rule(
    session: Session,
    user_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    lock: bool = False,
) -> SplitRule:
    stmt = _live_rules(user_id).where(SplitRule.id == rule_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    rule = session.scalars(stmt).one_or_none()
    if rule is None:
        raise NotFoundError(code="SPLIT_RULE_NOT_FOUND", message="Split rule not found.")
    return rule


def _lock_destination(
    session: Session,
    user_id: uuid.UUID,
    rule: SplitRuleCreateRequest | SplitRule,
) -> None:
    if rule.destination_type == "wallet":
        stmt = select(Wallet.id).where(
            Wallet.id == rule.wallet_id,
            Wallet.user_id == user_id,
            Wallet.archived_at.is_(None),
        )
        code, message = "WALLET_NOT_FOUND", "Wallet not found."
    else:
        stmt = select(Beneficiary.id).where(
            Beneficiary.id == rule.beneficiary_id,
            Beneficiary.user_id == user_id,
            Beneficiary.removed_at.is_(None),
        )
        code, message = "BENEFICIARY_NOT_FOUND", "Beneficiary not found."
    if session.scalar(stmt.with_for_update()) is None:
        raise NotFoundError(code=code, message=message)


def _duplicate_destination(existing_id: uuid.UUID | None) -> ConflictError:
    return ConflictError(
        code="RULE_ALREADY_EXISTS_FOR_DESTINATION",
        message="A split rule already exists for this destination.",
        details={"existing_rule_id": str(existing_id)} if existing_id is not None else {},
    )


def _save(
    session: Session,
    user: User,
    rule: SplitRule,
    action: str,
    ip_address: str | None,
) -> SplitRuleResponse:
    destination = (
        SplitRule.wallet_id == rule.wallet_id
        if rule.destination_type == "wallet"
        else SplitRule.beneficiary_id == rule.beneficiary_id
    )
    competing_rule = _live_rules(user.id).where(destination)
    if rule.id is not None:
        competing_rule = competing_rule.where(SplitRule.id != rule.id)
    competing_id = None
    try:
        if action in ("created", "updated"):
            # Keep the conflicting ID if the owner deletes that rule during rollback.
            with session.no_autoflush:
                competing_id = session.scalar(competing_rule.with_only_columns(SplitRule.id))
        if action == "updated" and competing_id is not None:
            # The destination is locked. Reject an occupied target before changing index entries.
            raise _duplicate_destination(competing_id)
        session.flush()
        audit_service.record(
            session,
            action=f"split_rule.{action}",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="split_rule",
            target_id=str(rule.id),
            ip_address=ip_address,
            metadata={"status": rule.status, "destination_type": rule.destination_type},
        )
        response = SplitRuleResponse.model_validate(rule)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint not in (WALLET_UNIQUE, BENEFICIARY_UNIQUE):
            raise
        existing_id = (
            session.scalar(competing_rule.with_only_columns(SplitRule.id)) or competing_id
        )
        raise _duplicate_destination(existing_id) from exc
    except Exception:
        session.rollback()
        raise
    return response


def create_rule(
    session: Session,
    user: User,
    payload: SplitRuleCreateRequest,
    *,
    ip_address: str | None,
) -> SplitRuleResponse:
    _lock_destination(session, user.id, payload)
    rule = SplitRule(user_id=user.id, **payload.model_dump())
    session.add(rule)
    return _save(session, user, rule, "created", ip_address)


def list_rules(session: Session, user: User) -> list[SplitRuleResponse]:
    stmt = _live_rules(user.id).order_by(SplitRule.priority, SplitRule.created_at, SplitRule.id)
    return [SplitRuleResponse.model_validate(rule) for rule in session.scalars(stmt)]


def get_rule(session: Session, user: User, rule_id: uuid.UUID) -> SplitRuleResponse:
    return SplitRuleResponse.model_validate(_get_rule(session, user.id, rule_id))


def update_rule(
    session: Session,
    user: User,
    rule_id: uuid.UUID,
    payload: SplitRuleUpdateRequest,
    *,
    ip_address: str | None,
) -> SplitRuleResponse:
    rule = _get_rule(session, user.id, rule_id, lock=True)
    changes = payload.model_dump(exclude_unset=True)
    configuration = {field: getattr(rule, field) for field in SplitRuleCreateRequest.model_fields}
    configuration.update(changes)
    try:
        validated = SplitRuleCreateRequest.model_validate(configuration)
    except ValidationError as exc:
        raise RequestValidationError(
            [
                {**error, "loc": ("body", *error["loc"])}
                for error in exc.errors(include_context=False)
            ]
        ) from exc
    _lock_destination(session, user.id, validated)
    for field in changes:
        setattr(rule, field, getattr(validated, field))
    return _save(session, user, rule, "updated", ip_address)


def delete_rule(
    session: Session,
    user: User,
    rule_id: uuid.UUID,
    *,
    ip_address: str | None,
) -> SplitRuleResponse:
    rule = _get_rule(session, user.id, rule_id, lock=True)
    rule.status = "deleted"
    rule.deleted_at = datetime.now(UTC)
    return _save(session, user, rule, "deleted", ip_address)


def transition_rule(
    session: Session,
    user: User,
    rule_id: uuid.UUID,
    transition: Transition,
    *,
    ip_address: str | None,
) -> SplitRuleResponse:
    rule = _get_rule(session, user.id, rule_id, lock=True)
    source, target, action = {
        "activate": ("draft", "active", "activated"),
        "pause": ("active", "paused", "paused"),
        "resume": ("paused", "active", "resumed"),
    }[transition]
    if rule.status != source:
        raise ConflictError(
            code="INVALID_RULE_TRANSITION",
            message="The split rule cannot perform this transition from its current status.",
        )
    if target == "active":
        _lock_destination(session, user.id, rule)
        assert_kyc_approved(session, user, action=RestrictedActionKind.RULE_ACTIVATION.value)
    rule.status = target
    return _save(session, user, rule, action, ip_address)


def destination_rule_summaries(
    session: Session,
    user_id: uuid.UUID,
    destination_type: DestinationType,
    destination_ids: list[uuid.UUID],
) -> dict[uuid.UUID, ExistingRuleSummary]:
    if not destination_ids:
        return {}
    column = SplitRule.wallet_id if destination_type == "wallet" else SplitRule.beneficiary_id
    rows = session.execute(
        select(column, SplitRule.id, SplitRule.status).where(
            SplitRule.user_id == user_id,
            SplitRule.status != "deleted",
            column.in_(destination_ids),
        )
    )
    return {
        destination_id: ExistingRuleSummary(id=rule_id, status=status)
        for destination_id, rule_id, status in rows
    }
