"""Add persisted split rules.

Revision ID: 0007_split_rules
Revises: 0006_flutterwave
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_split_rules"
down_revision = "0006_flutterwave"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "split_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("destination_type", sa.String(16), nullable=False),
        sa.Column("wallet_id", sa.Uuid(), sa.ForeignKey("wallets.id", ondelete="RESTRICT")),
        sa.Column(
            "beneficiary_id", sa.Uuid(), sa.ForeignKey("beneficiaries.id", ondelete="RESTRICT")
        ),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "(destination_type = 'wallet' AND wallet_id IS NOT NULL AND beneficiary_id IS NULL)"
            " OR (destination_type = 'beneficiary' AND beneficiary_id IS NOT NULL"
            " AND wallet_id IS NULL)",
            name="ck_split_rules_destination",
        ),
        sa.CheckConstraint(
            "(method = 'fixed' AND value > 0)"
            " OR (method = 'percentage' AND value BETWEEN 1 AND 10000)",
            name="ck_split_rules_value",
        ),
        sa.CheckConstraint("priority BETWEEN 1 AND 10", name="ck_split_rules_priority"),
        sa.CheckConstraint(
            "(status = 'deleted' AND deleted_at IS NOT NULL)"
            " OR (status IN ('draft', 'active', 'paused') AND deleted_at IS NULL)",
            name="ck_split_rules_lifecycle",
        ),
    )
    op.create_index("ix_split_rules_user_id", "split_rules", ["user_id"])
    for destination in ("wallet", "beneficiary"):
        column = f"{destination}_id"
        op.create_index(
            f"uq_split_rules_{destination}_non_deleted",
            "split_rules",
            [column],
            unique=True,
            postgresql_where=sa.text(f"{column} IS NOT NULL AND status != 'deleted'"),
        )


def downgrade() -> None:
    op.drop_table("split_rules")
