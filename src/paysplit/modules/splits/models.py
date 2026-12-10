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
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin

# SplitExecutionItem.reason of a pending payout that the provider holds for approval.
AWAITING_APPROVAL_REASON = "awaiting_provider_approval"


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
        # Only a confirmed leftover-balance run may have no salary payment.
        CheckConstraint(
            "salary_payment_id IS NOT NULL OR (trigger = 'manual' "
            "AND idempotency_key IS NOT NULL AND plan_token IS NOT NULL)",
            name="ck_split_executions_source",
        ),
        Index("ix_split_executions_owner_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # NULL for a run over the leftover salary-account balance.
    salary_payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("salary_payments.id", ondelete="RESTRICT")
    )
    plan_token: Mapped[str | None] = mapped_column(String(64))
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
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=True
    )


class SplitExecutionPayment(Base):
    """A salary payment consumed by a split run; one run may cover several payments."""

    __tablename__ = "split_execution_payments"

    salary_payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("salary_payments.id", ondelete="RESTRICT"), primary_key=True
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("split_executions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)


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
    rule_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False)
    destination_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BeneficiaryTransfer(TimestampMixin, Base):
    """Durable payout instruction; provider calls always happen after its reserve commits."""

    __tablename__ = "beneficiary_transfers"
    __table_args__ = (
        Index("ix_beneficiary_transfers_item", "execution_item_id"),
        Index(
            "uq_beneficiary_transfers_live_item",
            "execution_item_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'processing', 'success')"),
            sqlite_where=text("status IN ('pending', 'processing', 'success')"),
        ),
        UniqueConstraint("reference", name="uq_beneficiary_transfers_reference"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'success', 'failed', 'reversed')",
            name="ck_beneficiary_transfers_status",
        ),
        CheckConstraint(
            "funding_provenance IN ('simulated', 'provider_verified')",
            name="ck_beneficiary_transfers_provenance",
        ),
        CheckConstraint(
            "amount_kobo > 0 AND currency = 'NGN'", name="ck_beneficiary_transfers_amount"
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    execution_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("split_execution_items.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    reference: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_environment: Mapped[str] = mapped_column(String(16), nullable=False)
    funding_provenance: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_transfer_id: Mapped[str | None] = mapped_column(String(255))
    routing_snapshot_encrypted: Mapped[str] = mapped_column(String, nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    reservation_transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), nullable=False
    )
    settlement_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT")
    )
    release_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT")
    )
    reversal_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT")
    )
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TransferAttempt(Base):
    __tablename__ = "transfer_attempts"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('accepted', 'timeout', 'failed', 'unknown')",
            name="ck_transfer_attempts_outcome",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transfer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("beneficiary_transfers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    attempt_type: Mapped[str] = mapped_column(String(32), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WalletSalaryRequest(Base):
    __tablename__ = "wallet_salary_requests"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_wallet_salary_user_key"),
        UniqueConstraint("ledger_transaction_id", name="uq_wallet_salary_ledger_transaction"),
        CheckConstraint("amount_kobo > 0", name="ck_wallet_salary_amount"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ledger_transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), nullable=False
    )


class FundingMode(Base):
    """Database-side payout mode; deployment must explicitly promote verified-funds DBs."""

    __tablename__ = "app_funding_mode"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="simulator")
