"""Set Paystack as the provider for new collection accounts.

Revision ID: 0011_paystack
Revises: 0010_transfer_lifecycle
"""

from alembic import op

revision = "0011_paystack"
down_revision = "0010_transfer_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM collection_accounts
                WHERE provider NOT IN ('paystack', 'simulator')
                  AND (status IN ('active', 'pending') OR account_number IS NOT NULL)
            ) THEN
                RAISE EXCEPTION
                    'Reconcile existing provider accounts before switching to Paystack';
            END IF;
        END $$;
    """)
    op.alter_column("collection_accounts", "provider", server_default="paystack")


def downgrade() -> None:
    op.alter_column("collection_accounts", "provider", server_default="flutterwave")
