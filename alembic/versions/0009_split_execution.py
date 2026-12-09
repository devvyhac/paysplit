"""Persist funding provenance and split execution snapshots."""

import sqlalchemy as sa
from alembic import op

revision = "0009_split_execution"
down_revision = "0008_payment_simulator"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("salary_payments", sa.Column("funding_provenance", sa.String(32), nullable=True))
    op.execute("""
        UPDATE salary_payments SET funding_provenance = CASE
          WHEN provider = 'simulator' OR (
            provider = 'flutterwave' AND left(provider_reference, 16) = 'flutterwave:sim_'
          ) THEN 'simulated'
          WHEN status = 'credited' AND ledger_transaction_id IS NOT NULL THEN 'provider_verified'
          ELSE 'unknown' END
    """)
    op.alter_column("salary_payments", "funding_provenance", nullable=False)
    op.create_check_constraint(
        "ck_salary_payments_funding_provenance",
        "salary_payments",
        "funding_provenance IN ('simulated', 'provider_verified', 'unknown')",
    )

    op.create_table(
        "split_executions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "salary_payment_id",
            sa.Uuid(),
            sa.ForeignKey("salary_payments.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("funding_provenance", sa.String(32), nullable=False),
        sa.Column("base_amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("available_amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("remaining_kobo", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "completed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("salary_payment_id", name="uq_split_executions_salary_payment"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_split_executions_user_key"),
        sa.CheckConstraint(
            "trigger IN ('automatic', 'manual')", name="ck_split_executions_trigger"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'successful', 'partially_completed', 'failed')",
            name="ck_split_executions_status",
        ),
        sa.CheckConstraint("currency = 'NGN'", name="ck_split_executions_currency"),
        sa.CheckConstraint(
            "funding_provenance IN ('simulated', 'provider_verified', 'unknown')",
            name="ck_split_executions_provenance",
        ),
        sa.CheckConstraint(
            "base_amount_kobo >= 0 AND available_amount_kobo >= 0 AND remaining_kobo >= 0",
            name="ck_split_executions_amounts",
        ),
    )
    op.create_index(
        "ix_split_executions_owner_created", "split_executions", ["user_id", "created_at"]
    )

    op.create_table(
        "split_execution_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "execution_id",
            sa.Uuid(),
            sa.ForeignKey("split_executions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "rule_id",
            sa.Uuid(),
            sa.ForeignKey("split_rules.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("destination_type", sa.String(16), nullable=False),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.BigInteger(), nullable=False),
        sa.Column("requested_kobo", sa.BigInteger(), nullable=False),
        sa.Column("available_before_kobo", sa.BigInteger(), nullable=False),
        sa.Column("allocated_kobo", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(64)),
        sa.Column(
            "wallet_ledger_transaction_id",
            sa.Uuid(),
            sa.ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        ),
        sa.Column("rule_snapshot", sa.JSON(), nullable=False),
        sa.Column("destination_snapshot", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("execution_id", "ordinal", name="uq_split_execution_items_ordinal"),
        sa.CheckConstraint(
            "status IN ('pending', 'success', 'failed', 'skipped', 'reversed')",
            name="ck_split_execution_items_status",
        ),
        sa.CheckConstraint(
            "destination_type IN ('wallet', 'beneficiary')",
            name="ck_split_execution_items_destination",
        ),
        sa.CheckConstraint(
            "requested_kobo >= 0 AND available_before_kobo >= 0 AND allocated_kobo >= 0",
            name="ck_split_execution_items_amounts",
        ),
    )
    op.create_index(
        "ix_split_execution_items_execution_id", "split_execution_items", ["execution_id"]
    )


def downgrade() -> None:
    op.drop_table("split_execution_items")
    op.drop_index("ix_split_executions_owner_created", table_name="split_executions")
    op.drop_table("split_executions")
    op.drop_constraint("ck_salary_payments_funding_provenance", "salary_payments", type_="check")
    op.drop_column("salary_payments", "funding_provenance")
