"""SQLAlchemy model for user savings Wallets (E03-REQ-01, INV-1)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin

WALLET_CATEGORIES: tuple[str, ...] = (
    "savings",
    "emergency",
    "rent",
    "bills",
    "education",
    "travel",
    "investment",
    "other",
)


class Wallet(TimestampMixin, Base):
    """Internal savings wallet backed by a dedicated zero-balance LedgerAccount."""

    __tablename__ = "wallets"
    __table_args__ = (
        CheckConstraint(
            "category IN ('savings', 'emergency', 'rent', 'bills', "
            "'education', 'travel', 'investment', 'other')",
            name="ck_wallets_category",
        ),
        CheckConstraint(
            "target_amount_kobo IS NULL OR target_amount_kobo > 0",
            name="ck_wallets_target_amount_positive",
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
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_amount_kobo: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
