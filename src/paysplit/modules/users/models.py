"""SQLAlchemy model for user_profiles (E01-REQ-04)."""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from paysplit.common.db import Base, TimestampMixin


class UserProfile(TimestampMixin, Base):
    """User country, normalized E.164 phone, and optional expected salary day."""

    __tablename__ = "user_profiles"
    __table_args__ = (
        CheckConstraint(
            "expected_salary_day IS NULL OR "
            "(expected_salary_day >= 1 AND expected_salary_day <= 31)",
            name="ck_user_profiles_expected_salary_day",
        ),
        # Migration 0002 created this beside the unique index on user_id.
        UniqueConstraint("user_id", name="user_profiles_user_id_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    country: Mapped[str] = mapped_column(String(2), nullable=False)
    phone: Mapped[str] = mapped_column(String(32), nullable=False)
    expected_salary_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
