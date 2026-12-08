"""Create collection_accounts and salary_payments tables.

Revision ID: 0004_salary_collection
Revises: 0003_ledger_core
Create Date: 2026-12-08 15:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_salary_collection"
down_revision = "0003_ledger_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "collection_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "ledger_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "provider",
            sa.String(length=32),
            nullable=False,
            server_default="paystack",
        ),
        sa.Column("provider_customer_id", sa.String(length=128), nullable=True),
        sa.Column("provider_account_id", sa.String(length=128), nullable=True),
        sa.Column("account_number", sa.String(length=32), nullable=True),
        sa.Column("bank_name", sa.String(length=128), nullable=True),
        sa.Column("account_name", sa.String(length=255), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="NGN"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("last_error", sa.Text(), nullable=True),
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
            "status IN ('pending', 'active', 'failed')",
            name="ck_collection_accounts_status",
        ),
    )
    op.create_index(
        "uq_collection_accounts_account_number",
        "collection_accounts",
        ["account_number"],
        unique=True,
        postgresql_where=sa.text("account_number IS NOT NULL"),
    )

    op.create_table(
        "salary_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "collection_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("collection_accounts.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "ledger_transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
            nullable=True,
            unique=True,
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_reference", sa.String(length=255), nullable=False, unique=True),
        sa.Column("account_number", sa.String(length=32), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="NGN"),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "raw_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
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
        sa.CheckConstraint("amount_kobo > 0", name="ck_salary_payments_positive_amount"),
        sa.CheckConstraint(
            "status IN ('credited', 'unmatched')",
            name="ck_salary_payments_status",
        ),
    )
    op.create_index("ix_salary_payments_user_id", "salary_payments", ["user_id"])
    op.create_index(
        "ix_salary_payments_collection_account_id",
        "salary_payments",
        ["collection_account_id"],
    )
    op.create_index("ix_salary_payments_account_number", "salary_payments", ["account_number"])


def downgrade() -> None:
    op.drop_index("ix_salary_payments_account_number", table_name="salary_payments")
    op.drop_index("ix_salary_payments_collection_account_id", table_name="salary_payments")
    op.drop_index("ix_salary_payments_user_id", table_name="salary_payments")
    op.drop_table("salary_payments")

    op.drop_index("uq_collection_accounts_account_number", table_name="collection_accounts")
    op.drop_table("collection_accounts")
