"""Persisted split execution and immutable evaluation snapshots."""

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
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin


class SplitExecution(TimestampMixin, Base):
    __tablename__ = "split_executions"
    __table_args__ = (
        UniqueConstraint("salary_payment_id", name="uq_split_executions_salary_payment"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_split_executions_user_key"),
        CheckConstraint("trigger IN ('automatic', 'manual')", name="ck_split_executions_trigger"),
        CheckConstraint(
            "status IN ('pending', 'successful', 'partially_completed', 'failed')",
            name="ck_split_executions_status",
        ),
        CheckConstraint("currency = 'NGN'", name="ck_split_executions_currency"),
        Index("ix_split_executions_owner_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    salary_payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("salary_payments.id", ondelete="RESTRICT"), nullable=False
    )
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="successful")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
    funding_provenance: Mapped[str] = mapped_column(String(32), nullable=False)
    base_amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    available_amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remaining_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SplitExecutionItem(Base):
    __tablename__ = "split_execution_items"
    __table_args__ = (
        UniqueConstraint("execution_id", "ordinal", name="uq_split_execution_items_ordinal"),
        CheckConstraint(
            "status IN ('pending', 'success', 'failed', 'skipped', 'reversed')",
            name="ck_split_execution_items_status",
        ),
        CheckConstraint(
            "destination_type IN ('wallet', 'beneficiary')",
            name="ck_split_execution_items_destination",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("split_executions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("split_rules.id", ondelete="RESTRICT"), nullable=False
    )
    destination_type: Mapped[str] = mapped_column(String(16), nullable=False)
    destination_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    requested_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    available_before_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    allocated_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(64))
    wallet_ledger_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT")
    )
    rule_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    destination_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
