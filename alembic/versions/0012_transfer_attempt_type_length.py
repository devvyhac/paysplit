"""Widen transfer_attempts.attempt_type; job types such as dispatch_transfer exceed 16 chars.

Revision ID: 0012_transfer_attempt_type
Revises: 0011_paystack
"""

import sqlalchemy as sa
from alembic import op

revision = "0012_transfer_attempt_type"
down_revision = "0011_paystack"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "transfer_attempts",
        "attempt_type",
        existing_type=sa.String(16),
        type_=sa.String(32),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "transfer_attempts",
        "attempt_type",
        existing_type=sa.String(32),
        type_=sa.String(16),
        existing_nullable=False,
    )
