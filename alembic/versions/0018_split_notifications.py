"""Allow notifications about split rules that were not paid.

Revision ID: 0018_split_notifications
Revises: 0017_balance_split
"""

from alembic import op

revision = "0018_split_notifications"
down_revision = "0017_balance_split"
branch_labels = None
depends_on = None

_OLD = "'salary_received', 'payout_succeeded', 'payout_failed', 'payout_reversed'"
_NEW = f"{_OLD}, 'split_partial', 'split_skipped'"


def _set_types(types: str) -> None:
    op.drop_constraint("ck_notifications_type", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_type", "notifications", f"type IN ({types})")


def upgrade() -> None:
    _set_types(_NEW)


def downgrade() -> None:
    # Notifications are not money records, so the rows the old schema cannot hold are removed.
    op.execute("DELETE FROM notifications WHERE type IN ('split_partial', 'split_skipped')")
    _set_types(_OLD)
