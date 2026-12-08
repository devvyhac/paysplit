"""SQLAlchemy model for external bank Beneficiaries (E03-REQ-03, INV-14)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin

BENEFICIARY_CATEGORIES: tuple[str, ...] = (
    "family",
    "personal",
    "rent",
    "utilities",
    "education",
    "bills",
    "other",
)


class Beneficiary(TimestampMixin, Base):
    """Saved external Nigerian bank beneficiary with encrypted account number."""

    __tablename__ = "beneficiaries"
    __table_args__ = (
        CheckConstraint(
            "category IN ('family', 'personal', 'rent', 'utilities', "
            "'education', 'bills', 'other')",
            name="ck_beneficiaries_category",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    bank_code: Mapped[str] = mapped_column(String(32), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(128), nullable=False)
    account_number_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    account_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    narration: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provider_recipient_reference: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    removed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
