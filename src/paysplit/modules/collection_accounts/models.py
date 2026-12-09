"""SQLAlchemy model for dedicated virtual Salary Collection Accounts (E02-REQ-05)."""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin


class CollectionAccount(TimestampMixin, Base):
    """Per-user dedicated virtual account backed by a salary LedgerAccount."""

    __tablename__ = "collection_accounts"
    __table_args__ = (
        Index(
            "uq_collection_accounts_account_number",
            "account_number",
            unique=True,
            postgresql_where=text("account_number IS NOT NULL"),
        ),
        CheckConstraint(
            "status IN ('pending', 'active', 'failed')",
            name="ck_collection_accounts_status",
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
        unique=True,
    )
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="flutterwave")
    provider_customer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    account_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    account_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
