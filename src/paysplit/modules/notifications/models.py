"""In-app notification model. Holds no PII: only the event type, and for money its amount and id."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base

NOTIFICATION_TYPES: tuple[str, ...] = (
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
)


class Notification(Base):
    """One money or verification event shown to its owner."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "type IN ('salary_received', 'payout_succeeded', 'payout_failed', 'payout_reversed', "
            "'split_partial', 'split_skipped', 'split_completed', "
            "'kyc_approved', 'kyc_rejected', 'kyc_reverification_required')",
            name="ck_notifications_type",
        ),
        CheckConstraint(
            "type LIKE 'kyc%' OR (amount_kobo IS NOT NULL AND currency IS NOT NULL "
            "AND transaction_id IS NOT NULL)",
            name="ck_notifications_money_fields",
        ),
        Index("ix_notifications_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Names the event, not the delivery, so a replay cannot add a second row.
    event_key: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    # These three are NULL for verification results, which are not about money.
    amount_kobo: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    # The id the transactions API uses, e.g. "salary-<uuid>" or "transfer-<uuid>".
    transaction_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
