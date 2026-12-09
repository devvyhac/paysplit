"""Let one split run cover several salary payments.

Revision ID: 0014_split_exec_payments
Revises: 0013_email_otp
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_split_exec_payments"
down_revision = "0013_email_otp"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "split_execution_payments",
        sa.Column(
            "salary_payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("salary_payments.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "execution_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_executions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
    )
    op.create_index(
        "ix_split_execution_payments_execution_id", "split_execution_payments", ["execution_id"]
    )
    op.execute(
        """
        INSERT INTO split_execution_payments (salary_payment_id, execution_id, amount_kobo)
        SELECT salary_payment_id, id, base_amount_kobo FROM split_executions
        """
    )


def downgrade() -> None:
    op.drop_index("ix_split_execution_payments_execution_id", "split_execution_payments")
    op.drop_table("split_execution_payments")
