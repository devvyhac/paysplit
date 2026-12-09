"""Beneficiary transfer reservations, outcomes, and internal wallet returns."""

import sqlalchemy as sa
from alembic import op

from paysplit.common.config import Settings

revision = "0010_transfer_lifecycle"
down_revision = "0009_split_execution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    funding_mode = Settings().PAYOUT_FUNDING_MODE  # type: ignore[call-arg]
    op.alter_column("split_executions", "completed_at", nullable=True)
    op.create_table(
        "app_funding_mode",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.CheckConstraint(
            "id = 1 AND mode IN ('simulator','verified_funds')", name="ck_app_funding_mode"
        ),
    )
    op.execute(
        sa.text("INSERT INTO app_funding_mode (id, mode) VALUES (1, :mode)").bindparams(
            mode=funding_mode
        )
    )
    op.execute(
        """
        CREATE FUNCTION reject_app_funding_mode_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'app_funding_mode is immutable; provision a separate database';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER app_funding_mode_immutable
        BEFORE UPDATE OR DELETE ON app_funding_mode
        FOR EACH ROW EXECUTE FUNCTION reject_app_funding_mode_mutation()
        """
    )
    op.create_table(
        "beneficiary_transfers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "execution_item_id",
            sa.Uuid(),
            sa.ForeignKey("split_execution_items.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("reference", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("provider_environment", sa.String(16), nullable=False),
        sa.Column("funding_provenance", sa.String(32), nullable=False),
        sa.Column("provider_transfer_id", sa.String(255)),
        sa.Column("routing_snapshot_encrypted", sa.String(), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "reservation_transaction_id",
            sa.Uuid(),
            sa.ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "settlement_transaction_id",
            sa.Uuid(),
            sa.ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "release_transaction_id",
            sa.Uuid(),
            sa.ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "reversal_transaction_id",
            sa.Uuid(),
            sa.ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "reserved_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("succeeded_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("execution_item_id", name="uq_beneficiary_transfers_item"),
        sa.UniqueConstraint("reference", name="uq_beneficiary_transfers_reference"),
        sa.CheckConstraint(
            "status IN ('pending','processing','success','failed','reversed')",
            name="ck_beneficiary_transfers_status",
        ),
        sa.CheckConstraint(
            "funding_provenance IN ('simulated','provider_verified')",
            name="ck_beneficiary_transfers_provenance",
        ),
        sa.CheckConstraint(
            "amount_kobo > 0 AND currency = 'NGN'", name="ck_beneficiary_transfers_amount"
        ),
    )
    op.create_index("ix_beneficiary_transfers_user_id", "beneficiary_transfers", ["user_id"])
    op.create_table(
        "transfer_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "transfer_id",
            sa.Uuid(),
            sa.ForeignKey("beneficiary_transfers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("attempt_type", sa.String(16), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("detail", sa.String(255)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "outcome IN ('accepted','timeout','failed','unknown')",
            name="ck_transfer_attempts_outcome",
        ),
    )
    op.create_index("ix_transfer_attempts_transfer_id", "transfer_attempts", ["transfer_id"])
    op.create_table(
        "wallet_salary_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "wallet_id", sa.Uuid(), sa.ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column(
            "ledger_transaction_id",
            sa.Uuid(),
            sa.ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_wallet_salary_user_key"),
        sa.UniqueConstraint("ledger_transaction_id", name="uq_wallet_salary_ledger_transaction"),
        sa.CheckConstraint("amount_kobo > 0", name="ck_wallet_salary_amount"),
    )


def downgrade() -> None:
    op.drop_table("wallet_salary_requests")
    op.drop_index("ix_transfer_attempts_transfer_id", table_name="transfer_attempts")
    op.drop_table("transfer_attempts")
    op.drop_index("ix_beneficiary_transfers_user_id", table_name="beneficiary_transfers")
    op.drop_table("beneficiary_transfers")
    op.execute("DROP TRIGGER app_funding_mode_immutable ON app_funding_mode")
    op.execute("DROP FUNCTION reject_app_funding_mode_mutation()")
    op.drop_table("app_funding_mode")
    op.execute("UPDATE split_executions SET completed_at = started_at WHERE completed_at IS NULL")
    op.alter_column("split_executions", "completed_at", nullable=False)
