"""Allow a split run over the leftover salary-account balance, with no salary payment.

Revision ID: 0017_balance_split
Revises: 0016_notifications
"""

import sqlalchemy as sa
from alembic import op

revision = "0017_balance_split"
down_revision = "0016_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("split_executions", sa.Column("plan_token", sa.String(64), nullable=True))
    op.alter_column("split_executions", "salary_payment_id", nullable=True)
    op.create_check_constraint(
        "ck_split_executions_source",
        "split_executions",
        "salary_payment_id IS NOT NULL OR (trigger = 'manual' "
        "AND idempotency_key IS NOT NULL AND plan_token IS NOT NULL)",
    )


def downgrade() -> None:
    # Fails while balance runs exist: they are money records and are not deleted.
    op.drop_constraint("ck_split_executions_source", "split_executions", type_="check")
    op.alter_column("split_executions", "salary_payment_id", nullable=False)
    op.drop_column("split_executions", "plan_token")
