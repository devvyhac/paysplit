"""Allow a failed beneficiary payout to be retried with a new transfer attempt.

Revision ID: 0015_transfer_retry
Revises: 0014_split_exec_payments
"""

import sqlalchemy as sa
from alembic import op

revision = "0015_transfer_retry"
down_revision = "0014_split_exec_payments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_beneficiary_transfers_item", "beneficiary_transfers", type_="unique")
    op.create_index(
        "ix_beneficiary_transfers_item", "beneficiary_transfers", ["execution_item_id"]
    )
    # Failed and reversed attempts stay as history; only one attempt per item may move money.
    op.create_index(
        "uq_beneficiary_transfers_live_item",
        "beneficiary_transfers",
        ["execution_item_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'processing', 'success')"),
    )


def downgrade() -> None:
    op.drop_index("uq_beneficiary_transfers_live_item", "beneficiary_transfers")
    op.drop_index("ix_beneficiary_transfers_item", "beneficiary_transfers")
    op.create_unique_constraint(
        "uq_beneficiary_transfers_item", "beneficiary_transfers", ["execution_item_id"]
    )
