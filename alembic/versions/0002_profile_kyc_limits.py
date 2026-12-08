"""Create user_profiles, kyc_verifications, kyc_events, provider_events, and transaction_limits.

Revision ID: 0002_profile_kyc_limits
Revises: 0001_auth_audit_jobs
Create Date: 2026-12-08 00:00:00.000000
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_profile_kyc_limits"
down_revision = "0001_auth_audit_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("phone", sa.String(length=32), nullable=False),
        sa.Column("expected_salary_day", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "expected_salary_day IS NULL OR "
            "(expected_salary_day >= 1 AND expected_salary_day <= 31)",
            name="ck_user_profiles_expected_salary_day",
        ),
    )
    op.create_index("ix_user_profiles_user_id", "user_profiles", ["user_id"], unique=True)

    op.create_table(
        "kyc_verifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_reference", sa.String(length=128), nullable=True, unique=True),
        sa.Column(
            "overall_status",
            sa.String(length=32),
            nullable=False,
            server_default="not_started",
        ),
        sa.Column("id_type", sa.String(length=16), nullable=False),
        sa.Column("identifier_encrypted", sa.Text(), nullable=False),
        sa.Column("identifier_last4", sa.String(length=4), nullable=False),
        sa.Column(
            "identity_status",
            sa.String(length=32),
            nullable=False,
            server_default="not_started",
        ),
        sa.Column(
            "liveness_status",
            sa.String(length=32),
            nullable=False,
            server_default="not_started",
        ),
        sa.Column("tier", sa.String(length=32), nullable=False, server_default="unverified"),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("id_type IN ('bvn', 'nin')", name="ck_kyc_verifications_id_type"),
        sa.CheckConstraint(
            "overall_status IN ('not_started', 'in_progress', 'pending_review', "
            "'action_required', 'approved', 'rejected', 'reverification_required')",
            name="ck_kyc_verifications_overall_status",
        ),
        sa.CheckConstraint("tier IN ('unverified', 'verified')", name="ck_kyc_verifications_tier"),
    )
    op.create_index("ix_kyc_verifications_user_id", "kyc_verifications", ["user_id"])
    op.create_index(
        "ix_kyc_verifications_overall_status",
        "kyc_verifications",
        ["overall_status"],
    )

    op.create_table(
        "kyc_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "verification_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("kyc_verifications.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("raw_status", sa.String(length=64), nullable=False),
        sa.Column("mapped_status", sa.String(length=32), nullable=False),
        sa.Column("payload_reference", sa.String(length=255), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_kyc_events_verification_id", "kyc_events", ["verification_id"])

    op.create_table(
        "provider_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("event_key", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("signature_valid", sa.Boolean(), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("provider", "event_key", name="uq_provider_events_provider_key"),
    )
    op.create_index("ix_provider_events_provider", "provider_events", ["provider"])

    op.create_table(
        "transaction_limits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tier", sa.String(length=32), nullable=False, unique=True),
        sa.Column("per_transfer_cap_kobo", sa.BigInteger(), nullable=False),
        sa.Column("daily_cap_kobo", sa.BigInteger(), nullable=False),
        sa.Column("monthly_cap_kobo", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="NGN"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("tier IN ('unverified', 'verified')", name="ck_transaction_limits_tier"),
    )

    limits_table = sa.table(
        "transaction_limits",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tier", sa.String(length=32)),
        sa.column("per_transfer_cap_kobo", sa.BigInteger()),
        sa.column("daily_cap_kobo", sa.BigInteger()),
        sa.column("monthly_cap_kobo", sa.BigInteger()),
        sa.column("currency", sa.String(length=3)),
    )
    op.bulk_insert(
        limits_table,
        [
            {
                "id": uuid.UUID("00000000-0000-0000-0000-000000000001"),
                "tier": "unverified",
                "per_transfer_cap_kobo": 0,
                "daily_cap_kobo": 0,
                "monthly_cap_kobo": 0,
                "currency": "NGN",
            },
            {
                "id": uuid.UUID("00000000-0000-0000-0000-000000000002"),
                "tier": "verified",
                "per_transfer_cap_kobo": 50_000_000,
                "daily_cap_kobo": 200_000_000,
                "monthly_cap_kobo": 1_000_000_000,
                "currency": "NGN",
            },
        ],
    )


def downgrade() -> None:
    op.drop_table("transaction_limits")
    op.drop_index("ix_provider_events_provider", table_name="provider_events")
    op.drop_table("provider_events")
    op.drop_index("ix_kyc_events_verification_id", table_name="kyc_events")
    op.drop_table("kyc_events")
    op.drop_index("ix_kyc_verifications_overall_status", table_name="kyc_verifications")
    op.drop_index("ix_kyc_verifications_user_id", table_name="kyc_verifications")
    op.drop_table("kyc_verifications")
    op.drop_index("ix_user_profiles_user_id", table_name="user_profiles")
    op.drop_table("user_profiles")
