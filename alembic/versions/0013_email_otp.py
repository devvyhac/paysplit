"""Add email OTP code columns to one_time_tokens.

Revision ID: 0013_email_otp
Revises: 0012_transfer_attempt_type
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_email_otp"
down_revision = "0012_transfer_attempt_type"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("one_time_tokens", sa.Column("code_hash", sa.String(64), nullable=True))
    op.add_column(
        "one_time_tokens",
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("one_time_tokens", "failed_attempts")
    op.drop_column("one_time_tokens", "code_hash")
