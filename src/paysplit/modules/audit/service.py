"""Append-only audit log writer (INV-14, E12-S1)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from paysplit.common.logging import get_request_id, scrub_value
from paysplit.modules.audit.models import AuditLog


def record(
    session: Session,
    *,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    actor_role: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    ip_address: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Append an immutable audit log entry within the caller's DB transaction."""
    safe_metadata = scrub_value(metadata or {})
    entry = AuditLog(
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        ip_address=ip_address,
        request_id=get_request_id(),
        metadata_json=safe_metadata if isinstance(safe_metadata, dict) else {},
    )
    session.add(entry)
    return entry
