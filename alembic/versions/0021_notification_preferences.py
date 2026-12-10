"""Let a user turn off the monthly split summary email.

Existing users start with it on, like new ones.

Revision ID: 0021_notification_preferences
Revises: 0020_security_cleanup
"""

import sqlalchemy as sa
from alembic import op

revision = "0021_notification_preferences"
down_revision = "0020_security_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "monthly_split_summary_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "monthly_split_summary_enabled")
