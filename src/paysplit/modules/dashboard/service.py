"""Dashboard summary (E05-REQ-01): one read of the caller's money position, in kobo.

Money-moved totals come from the transaction history read model and balances from the ledger
accounts. All totals cover the account's whole life, so that:

    salary_received == allocated + pending_payouts + remaining_salary - wallet_returned
    total_wallet_balance == wallet_allocated - wallet_returned
"""

from __future__ import annotations

import uuid
from datetime import date

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from paysplit.common.errors import NotFoundError
from paysplit.common.schemas import BaseResponse
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts import service as collection_service
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.transactions.service import type_totals
from paysplit.modules.users import service as users_service
from paysplit.modules.wallets.models import Wallet


class DashboardWallet(BaseResponse):
    id: uuid.UUID
    name: str
    category: str
    balance_kobo: int


class DashboardResponse(BaseResponse):
    currency: str = "NGN"
    salary_received_kobo: int = Field(description="Confirmed salary pay-ins")
    allocated_kobo: int = Field(description="wallet_allocated_kobo + beneficiary_paid_kobo")
    wallet_allocated_kobo: int = Field(description="Salary moved into wallets by splits")
    beneficiary_paid_kobo: int = Field(
        description="Successful payouts; failed and reversed payouts are not counted"
    )
    pending_payouts_kobo: int = Field(
        description="Payouts still pending or processing; already taken from the salary balance"
    )
    wallet_returned_kobo: int = Field(description="Moved from wallets back to salary")
    remaining_salary_kobo: int = Field(description="Salary account ledger balance")
    total_wallet_balance_kobo: int
    wallets: list[DashboardWallet] = Field(description="Wallets that are not archived")
    expected_salary_day: int | None
    next_expected_salary_date: date | None


def _remaining_salary(session: Session, user: User) -> int:
    try:
        return collection_service.get_salary_balance(session, user=user).balance_kobo
    except NotFoundError:
        return 0  # No salary account yet.


def get_dashboard(session: Session, *, user: User) -> DashboardResponse:
    totals = type_totals(session, user_id=user.id)
    wallet_allocated = totals.get(("wallet_allocation", "success"), 0)
    beneficiary_paid = totals.get(("beneficiary_transfer", "success"), 0)
    wallets = [
        DashboardWallet(id=w.id, name=w.name, category=w.category, balance_kobo=balance)
        for w, balance in session.execute(
            select(Wallet, LedgerAccount.cached_balance)
            .join(LedgerAccount, LedgerAccount.id == Wallet.ledger_account_id)
            .where(Wallet.user_id == user.id, Wallet.archived_at.is_(None))
            .order_by(Wallet.created_at.desc(), Wallet.id.desc())
        )
    ]
    profile = users_service.get_me(session, user=user).profile
    return DashboardResponse(
        salary_received_kobo=totals.get(("salary_received", "success"), 0),
        allocated_kobo=wallet_allocated + beneficiary_paid,
        wallet_allocated_kobo=wallet_allocated,
        beneficiary_paid_kobo=beneficiary_paid,
        pending_payouts_kobo=totals.get(("beneficiary_transfer", "pending"), 0)
        + totals.get(("beneficiary_transfer", "processing"), 0),
        wallet_returned_kobo=totals.get(("wallet_to_salary", "success"), 0),
        remaining_salary_kobo=_remaining_salary(session, user),
        total_wallet_balance_kobo=sum(w.balance_kobo for w in wallets),
        wallets=wallets,
        expected_salary_day=profile.expected_salary_day if profile else None,
        next_expected_salary_date=profile.next_expected_salary_date if profile else None,
    )
