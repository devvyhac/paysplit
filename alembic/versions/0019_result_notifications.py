"""Allow notifications about completed splits and verification results.

Revision ID: 0019_result_notifications
Revises: 0018_split_notifications
"""

import sqlalchemy as sa
from alembic import op

revision = "0019_result_notifications"
down_revision = "0018_split_notifications"
branch_labels = None
depends_on = None

_OLD = (
    "'salary_received', 'payout_succeeded', 'payout_failed', 'payout_reversed', "
    "'split_partial', 'split_skipped'"
)
_ADDED = "'split_completed', 'kyc_approved', 'kyc_rejected', 'kyc_reverification_required'"
_MONEY_COLUMNS = (
    ("amount_kobo", sa.BigInteger()),
    ("currency", sa.String(3)),
    ("transaction_id", sa.String(64)),
)


def _set_types(types: str) -> None:
    op.drop_constraint("ck_notifications_type", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_type", "notifications", f"type IN ({types})")


def upgrade() -> None:
    _set_types(f"{_OLD}, {_ADDED}")
    for name, type_ in _MONEY_COLUMNS:
        op.alter_column("notifications", name, existing_type=type_, nullable=True)
    op.create_check_constraint(
        "ck_notifications_money_fields",
        "notifications",
        "type LIKE 'kyc%' OR (amount_kobo IS NOT NULL AND currency IS NOT NULL "
        "AND transaction_id IS NOT NULL)",
    )


def downgrade() -> None:
    # Notifications are not money records, so the rows the old schema cannot hold are removed.
    op.execute(f"DELETE FROM notifications WHERE type IN ({_ADDED})")  # noqa: S608 - constants
    op.drop_constraint("ck_notifications_money_fields", "notifications", type_="check")
    for name, type_ in _MONEY_COLUMNS:
        op.alter_column("notifications", name, existing_type=type_, nullable=False)
    _set_types(_OLD)
