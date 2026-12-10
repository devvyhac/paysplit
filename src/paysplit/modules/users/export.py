"""Owner-only export of a user's data (E05-REQ-03).

Every field is listed explicitly, so a new model column is not exported by accident. Account
numbers are masked, and credentials, hashes, encrypted columns and provider identifiers are
left out.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from paysplit.common.schemas import BaseResponse
from paysplit.common.security import mask_identifier
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.transactions.service import all_transactions
from paysplit.modules.users.models import UserProfile
from paysplit.modules.wallets.models import Wallet


class ExportProfile(BaseResponse):
    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    role: str
    status: str
    email_verified_at: datetime | None
    created_at: datetime
    country: str | None = None
    phone: str | None = None
    expected_salary_day: int | None = None
    monthly_split_summary_enabled: bool


class ExportAccount(BaseResponse):
    id: uuid.UUID
    type: str = "salary"
    bank_name: str | None
    account_name: str | None
    account_number_masked: str | None
    status: str
    currency: str
    balance_kobo: int
    created_at: datetime


class ExportWallet(BaseResponse):
    id: uuid.UUID
    name: str
    category: str
    description: str | None
    target_amount_kobo: int | None
    balance_kobo: int
    currency: str
    archived_at: datetime | None
    created_at: datetime


class ExportBeneficiary(BaseResponse):
    id: uuid.UUID
    name: str
    category: str
    bank_code: str
    bank_name: str
    account_number_masked: str
    account_name: str
    narration: str | None
    removed_at: datetime | None
    created_at: datetime


class ExportDestinations(BaseResponse):
    wallets: list[ExportWallet]
    beneficiaries: list[ExportBeneficiary]


class ExportRule(BaseResponse):
    id: uuid.UUID
    name: str
    destination_type: str
    wallet_id: uuid.UUID | None
    beneficiary_id: uuid.UUID | None
    method: str
    value: int
    priority: int
    status: str
    deleted_at: datetime | None
    created_at: datetime


class ExportTransaction(BaseResponse):
    id: str
    type: str
    reference: str
    description: str
    source: str
    destination: str
    status: str
    amount_kobo: int
    currency: str
    occurred_at: datetime
    wallet_id: uuid.UUID | None
    beneficiary_id: uuid.UUID | None
    category: str | None


class DataExport(BaseResponse):
    generated_at: datetime
    profile: ExportProfile
    accounts: list[ExportAccount] = Field(description="Salary collection account, if any")
    destinations: ExportDestinations
    rules: list[ExportRule]
    transactions: list[ExportTransaction]


def export_filename(generated_at: datetime) -> str:
    day: date = generated_at.date()
    return f"paysplit-export-{day.isoformat()}.json"


def build_export(session: Session, *, user: User, ip_address: str | None) -> DataExport:
    """Collect the caller's records and audit the export before it is returned."""
    profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    collection = session.scalars(
        select(CollectionAccount).where(CollectionAccount.user_id == user.id)
    ).all()
    wallets = session.scalars(
        select(Wallet).where(Wallet.user_id == user.id).order_by(Wallet.created_at, Wallet.id)
    ).all()
    beneficiaries = session.scalars(
        select(Beneficiary)
        .where(Beneficiary.user_id == user.id)
        .order_by(Beneficiary.created_at, Beneficiary.id)
    ).all()
    rules = session.scalars(
        select(SplitRule)
        .where(SplitRule.user_id == user.id)
        .order_by(SplitRule.created_at, SplitRule.id)
    ).all()
    balances = {
        account_id: int(balance)
        for account_id, balance in session.execute(
            select(LedgerAccount.id, LedgerAccount.cached_balance).where(
                LedgerAccount.user_id == user.id
            )
        )
    }

    export = DataExport(
        generated_at=datetime.now(UTC),
        profile=ExportProfile(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            role=user.role,
            status=user.status,
            email_verified_at=user.email_verified_at,
            created_at=user.created_at,
            country=profile.country if profile else None,
            phone=profile.phone if profile else None,
            expected_salary_day=profile.expected_salary_day if profile else None,
            monthly_split_summary_enabled=user.monthly_split_summary_enabled,
        ),
        accounts=[
            ExportAccount(
                id=a.id,
                bank_name=a.bank_name,
                account_name=a.account_name,
                account_number_masked=(
                    mask_identifier(a.account_number) if a.account_number else None
                ),
                status=a.status,
                currency=a.currency,
                balance_kobo=balances[a.ledger_account_id],
                created_at=a.created_at,
            )
            for a in collection
        ],
        destinations=ExportDestinations(
            wallets=[
                ExportWallet(
                    id=w.id,
                    name=w.name,
                    category=w.category,
                    description=w.description,
                    target_amount_kobo=w.target_amount_kobo,
                    balance_kobo=balances[w.ledger_account_id],
                    currency=w.currency,
                    archived_at=w.archived_at,
                    created_at=w.created_at,
                )
                for w in wallets
            ],
            beneficiaries=[
                ExportBeneficiary(
                    id=b.id,
                    name=b.name,
                    category=b.category,
                    bank_code=b.bank_code,
                    bank_name=b.bank_name,
                    # Built from the stored last four digits; the full number is never decrypted.
                    account_number_masked=mask_identifier(f"000000{b.account_last4}"),
                    account_name=b.account_name,
                    narration=b.narration,
                    removed_at=b.removed_at,
                    created_at=b.created_at,
                )
                for b in beneficiaries
            ],
        ),
        rules=[ExportRule.model_validate(rule) for rule in rules],
        transactions=[
            ExportTransaction.model_validate(item)
            for item in all_transactions(session, user_id=user.id)
        ],
    )

    audit_service.record(
        session,
        action="user.data_exported",
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
        metadata={
            "wallets": len(wallets),
            "beneficiaries": len(beneficiaries),
            "rules": len(rules),
            "transactions": len(export.transactions),
        },
    )
    session.commit()
    return export
