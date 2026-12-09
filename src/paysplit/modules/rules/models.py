"""Persistent split rule configuration."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin

WALLET_UNIQUE = "uq_split_rules_wallet_non_deleted"
BENEFICIARY_UNIQUE = "uq_split_rules_beneficiary_non_deleted"


class SplitRule(TimestampMixin, Base):
    __tablename__ = "split_rules"
    __table_args__ = (
        CheckConstraint(
            "(destination_type = 'wallet' AND wallet_id IS NOT NULL AND beneficiary_id IS NULL)"
            " OR (destination_type = 'beneficiary' AND beneficiary_id IS NOT NULL"
            " AND wallet_id IS NULL)",
            name="ck_split_rules_destination",
        ),
        CheckConstraint(
            "(method = 'fixed' AND value > 0)"
            " OR (method = 'percentage' AND value BETWEEN 1 AND 10000)",
            name="ck_split_rules_value",
        ),
        CheckConstraint("priority BETWEEN 1 AND 10", name="ck_split_rules_priority"),
        CheckConstraint(
            "(status = 'deleted' AND deleted_at IS NOT NULL)"
            " OR (status IN ('draft', 'active', 'paused') AND deleted_at IS NULL)",
            name="ck_split_rules_lifecycle",
        ),
        Index(
            WALLET_UNIQUE,
            "wallet_id",
            unique=True,
            postgresql_where=text("wallet_id IS NOT NULL AND status != 'deleted'"),
        ),
        Index(
            BENEFICIARY_UNIQUE,
            "beneficiary_id",
            unique=True,
            postgresql_where=text("beneficiary_id IS NOT NULL AND status != 'deleted'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    destination_type: Mapped[str] = mapped_column(String(16))
    wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wallets.id", ondelete="RESTRICT")
    )
    beneficiary_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("beneficiaries.id", ondelete="RESTRICT"),
    )
    method: Mapped[str] = mapped_column(String(16))
    value: Mapped[int] = mapped_column(BigInteger)
    priority: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
