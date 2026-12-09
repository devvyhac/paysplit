"""Set Flutterwave as the provider for new collection accounts.

Revision ID: 0006_flutterwave
Revises: 0005_wallets_beneficiaries
"""

from alembic import op

revision = "0006_flutterwave"
down_revision = "0005_wallets_beneficiaries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM collection_accounts
                WHERE provider <> 'flutterwave'
                  AND (status IN ('active', 'pending') OR account_number IS NOT NULL)
            ) THEN
                RAISE EXCEPTION
                    'Reconcile existing provider accounts before switching to Flutterwave';
            END IF;
        END $$;
    """)
    op.alter_column("collection_accounts", "provider", server_default="flutterwave")


def downgrade() -> None:
    op.alter_column("collection_accounts", "provider", server_default="paystack")
