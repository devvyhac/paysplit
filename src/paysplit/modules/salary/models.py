"""SQLAlchemy model for inbound salary_payments (E02-REQ-07, INV-1, INV-5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin


class SalaryPayment(TimestampMixin, Base):
    """Idempotent record of a confirmed or unmatched salary pay-in."""

    __tablename__ = "salary_payments"
    __table_args__ = (
        CheckConstraint("amount_kobo > 0", name="ck_salary_payments_positive_amount"),
        CheckConstraint("status IN ('credited', 'unmatched')", name="ck_salary_payments_status"),
        CheckConstraint(
            "funding_provenance IN ('simulated', 'provider_verified', 'unknown')",
            name="ck_salary_payments_funding_provenance",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    collection_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("collection_accounts.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    ledger_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_reference: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    account_number: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    funding_provenance: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
    )


class SimulatedPayIn(TimestampMixin, Base):
    """Durable admin request and outcome for one simulated provider event."""

    __tablename__ = "simulated_pay_ins"
    __table_args__ = (
        UniqueConstraint("admin_id", "idempotency_key", name="uq_simulated_pay_ins_admin_key"),
        CheckConstraint("amount_kobo > 0", name="ck_simulated_pay_ins_amount"),
        CheckConstraint("delay_seconds BETWEEN 0 AND 3600", name="ck_simulated_pay_ins_delay"),
        CheckConstraint(
            "(status = 'scheduled' AND credited_at IS NULL AND failure_code IS NULL)"
            " OR (status = 'credited' AND credited_at IS NOT NULL AND failure_code IS NULL)"
            " OR (status = 'failed' AND credited_at IS NULL AND failure_code IS NOT NULL)",
            name="ck_simulated_pay_ins_outcome",
        ),
    )

    reference: Mapped[str] = mapped_column(String(64), primary_key=True)
    admin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    collection_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("collection_accounts.id", ondelete="RESTRICT")
    )
    account_number: Mapped[str] = mapped_column(String(32))
    amount_kobo: Mapped[int] = mapped_column(BigInteger)
    delay_seconds: Mapped[int] = mapped_column(Integer)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="scheduled")
    credited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(64))
