"""Purge secrets from finished email jobs and pause rules whose destination is gone.

Data only. Active rules totalling over 100% are left alone: which one to change is the
owner's decision, and the dashboard asks them.

Revision ID: 0020_security_cleanup
Revises: 0019_result_notifications
"""

from alembic import op

revision = "0020_security_cleanup"
down_revision = "0019_result_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE jobs SET payload = payload - 'html' - 'text'
        WHERE status IN ('completed', 'dead_letter')
          AND payload ->> 'template' IN ('password_reset', 'email_verify')
        """
    )
    # One statement, so every rule paused here has its audit record.
    op.execute(
        """
        WITH paused AS (
            UPDATE split_rules AS r SET status = 'paused', updated_at = now()
            WHERE r.status = 'active' AND (
                r.wallet_id IN (SELECT id FROM wallets WHERE archived_at IS NOT NULL)
                OR r.beneficiary_id IN (
                    SELECT id FROM beneficiaries WHERE removed_at IS NOT NULL
                )
            )
            RETURNING r.id, r.destination_type
        )
        INSERT INTO audit_logs (id, actor_role, action, target_type, target_id, metadata_json)
        SELECT gen_random_uuid(), 'system', 'split_rule.paused', 'split_rule', id::text,
               jsonb_build_object(
                   'status', 'paused',
                   'destination_type', destination_type,
                   'reason', 'destination_removed'
               )
        FROM paused
        """
    )


def downgrade() -> None:
    # Purged email bodies are gone for good, and resuming a rule with no destination is refused.
    pass
