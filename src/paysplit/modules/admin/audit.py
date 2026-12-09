"""Record that an admin read user data."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User


def record_read(
    session: Session,
    request: Request,
    admin: User,
    action: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append and commit the audit entry; a read that cannot be audited fails."""
    audit_service.record(
        session,
        action=action,
        actor_user_id=admin.id,
        actor_role="admin",
        target_type=target_type,
        target_id=target_id,
        ip_address=request.client.host if request.client else None,
        metadata=metadata,
    )
    session.commit()
