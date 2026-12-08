"""SQLAlchemy models for KYC verifications, events, and transaction limits."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from paysplit.common.db import Base, TimestampMixin


class KycVerification(TimestampMixin, Base):
    """User KYC verification record with encrypted identifier and masked last4."""

    __tablename__ = "kyc_verifications"
    __table_args__ = (
        CheckConstraint("id_type IN ('bvn', 'nin')", name="ck_kyc_verifications_id_type"),
        CheckConstraint(
            "overall_status IN ('not_started', 'in_progress', 'pending_review', "
            "'action_required', 'approved', 'rejected', 'reverification_required')",
            name="ck_kyc_verifications_overall_status",
        ),
        CheckConstraint(
            "tier IN ('unverified', 'verified')",
            name="ck_kyc_verifications_tier",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_reference: Mapped[str | None] = mapped_column(
        String(128),
        unique=True,
        nullable=True,
    )
    overall_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_started",
        index=True,
    )
    id_type: Mapped[str] = mapped_column(String(16), nullable=False)
    identifier_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    identifier_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    identity_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_started",
    )
    liveness_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_started",
    )
    tier: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    events: Mapped[list[KycEvent]] = relationship(
        back_populates="verification",
        cascade="all, delete-orphan",
    )


class KycEvent(TimestampMixin, Base):
    """Append-only log of provider status transitions for a KYC verification."""

    __tablename__ = "kyc_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    verification_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("kyc_verifications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    raw_status: Mapped[str] = mapped_column(String(64), nullable=False)
    mapped_status: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    verification: Mapped[KycVerification] = relationship(back_populates="events")


class TransactionLimit(TimestampMixin, Base):
    """Tiered disbursement limits in integer kobo (INV-1, INV-8)."""

    __tablename__ = "transaction_limits"
    __table_args__ = (
        CheckConstraint("tier IN ('unverified', 'verified')", name="ck_transaction_limits_tier"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tier: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    per_transfer_cap_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    daily_cap_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    monthly_cap_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
