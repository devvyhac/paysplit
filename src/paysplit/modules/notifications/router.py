"""In-app notification endpoints, owner only."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.schemas import BaseRequest
from paysplit.modules.auth.dependencies import require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.notifications import service

router = APIRouter(prefix="/notifications", tags=["Notifications"])
Database = Annotated[Session, Depends(get_db)]
Verified = Annotated[User, Depends(require_verified_email)]


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    type: Literal[
        "salary_received",
        "payout_succeeded",
        "payout_failed",
        "payout_reversed",
        "split_partial",
        "split_skipped",
        "split_completed",
        "kyc_approved",
        "kyc_rejected",
        "kyc_reverification_required",
    ]
    amount_kobo: int | None
    currency: str | None
    transaction_id: str | None
    read_at: datetime | None
    created_at: datetime


class NotificationList(BaseModel):
    total: int
    unread_count: int
    limit: int
    offset: int
    items: list[NotificationResponse]


class OptionalPreferences(BaseModel):
    monthly_split_summary: bool


class NotificationPreferences(BaseModel):
    optional: OptionalPreferences
    mandatory: list[Literal["security", "verification", "money_movement"]]


class UpdatePreferencesRequest(BaseRequest):
    monthly_split_summary: StrictBool


@router.get("/preferences", response_model=NotificationPreferences)
def get_notification_preferences(user: Verified) -> dict[str, Any]:
    """Which emails the caller can turn off, and which are always sent."""
    return service.get_preferences(user)


@router.put("/preferences", response_model=NotificationPreferences)
def update_notification_preferences(
    payload: UpdatePreferencesRequest, request: Request, user: Verified, session: Database
) -> dict[str, Any]:
    """Turn the optional email on or off. Mandatory notices cannot be turned off."""
    return service.update_preferences(
        session,
        user=user,
        monthly_split_summary=payload.monthly_split_summary,
        ip_address=request.client.host if request.client else None,
    )


@router.get("", response_model=NotificationList)
def list_notifications(
    user: Verified,
    session: Database,
    unread: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List the caller's notifications, newest first."""
    return service.list_notifications(
        session, user_id=user.id, unread_only=unread, limit=limit, offset=offset
    )


@router.post("/{notification_id}/read", response_model=NotificationResponse)
def mark_notification_read(notification_id: UUID, user: Verified, session: Database) -> Any:
    """Mark one notification read. Repeating the call changes nothing."""
    return service.mark_read(session, user_id=user.id, notification_id=notification_id)
