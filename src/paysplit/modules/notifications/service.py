"""Read and mark-as-read operations, always scoped to the owner."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from paysplit.common.errors import NotFoundError
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.notifications.models import Notification


def list_notifications(
    session: Session, *, user_id: UUID, unread_only: bool, limit: int, offset: int
) -> dict[str, Any]:
    owned = [Notification.user_id == user_id]
    unread = [*owned, Notification.read_at.is_(None)]
    filters = unread if unread_only else owned

    def count(where: list[Any]) -> int:
        return session.scalar(select(func.count()).select_from(Notification).where(*where)) or 0

    items = session.scalars(
        select(Notification)
        .where(*filters)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "total": count(filters),
        "unread_count": count(unread),
        "limit": limit,
        "offset": offset,
        "items": items,
    }


def mark_read(session: Session, *, user_id: UUID, notification_id: UUID) -> Notification:
    """Mark one of the caller's notifications read; the first read time is kept."""
    owned = (Notification.id == notification_id, Notification.user_id == user_id)
    session.execute(
        update(Notification)
        .where(*owned, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    notification = session.scalar(select(Notification).where(*owned))
    if notification is None:
        raise NotFoundError(code="NOTIFICATION_NOT_FOUND", message="Notification not found.")
    session.commit()
    return notification


# Sent whatever the preferences say; listed so a settings screen can show them as locked.
MANDATORY_CATEGORIES: tuple[str, ...] = ("security", "verification", "money_movement")


def get_preferences(user: User) -> dict[str, Any]:
    return {
        "optional": {"monthly_split_summary": user.monthly_split_summary_enabled},
        "mandatory": list(MANDATORY_CATEGORIES),
    }


def update_preferences(
    session: Session, *, user: User, monthly_split_summary: bool, ip_address: str | None
) -> dict[str, Any]:
    """Save the caller's choice; only a real change is audited."""
    if user.monthly_split_summary_enabled != monthly_split_summary:
        user.monthly_split_summary_enabled = monthly_split_summary
        session.add(user)
        audit_service.record(
            session,
            action="user.notification_preferences_updated",
            actor_user_id=user.id,
            actor_role=user.role,
            target_type="user",
            target_id=str(user.id),
            ip_address=ip_address,
            metadata={"monthly_split_summary": monthly_split_summary},
        )
        session.commit()
    return get_preferences(user)
