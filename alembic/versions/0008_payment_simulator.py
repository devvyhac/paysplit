"""Store durable admin pay-in simulator requests."""

import sqlalchemy as sa
from alembic import op

revision = "0008_payment_simulator"
down_revision = "0007_split_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "simulated_pay_ins",
        sa.Column("reference", sa.String(64), primary_key=True),
        sa.Column(
            "admin_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column(
            "customer_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "collection_account_id",
            sa.Uuid(),
            sa.ForeignKey("collection_accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("account_number", sa.String(32), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("delay_seconds", sa.Integer(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("credited_at", sa.DateTime(timezone=True)),
        sa.Column("failure_code", sa.String(64)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("admin_id", "idempotency_key", name="uq_simulated_pay_ins_admin_key"),
        sa.CheckConstraint("amount_kobo > 0", name="ck_simulated_pay_ins_amount"),
        sa.CheckConstraint("delay_seconds BETWEEN 0 AND 3600", name="ck_simulated_pay_ins_delay"),
        sa.CheckConstraint(
            "(status = 'scheduled' AND credited_at IS NULL AND failure_code IS NULL)"
            " OR (status = 'credited' AND credited_at IS NOT NULL AND failure_code IS NULL)"
            " OR (status = 'failed' AND credited_at IS NULL AND failure_code IS NOT NULL)",
            name="ck_simulated_pay_ins_outcome",
        ),
    )


def downgrade() -> None:
    op.execute("DELETE FROM jobs WHERE job_type = 'simulated_pay_in'")
    op.drop_table("simulated_pay_ins")
