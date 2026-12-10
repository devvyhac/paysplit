"""Dashboard summary and balances (E05-REQ-01): one read of the caller's money position, in kobo.

Money-moved totals come from the transaction history read model and balances from the ledger
accounts. All totals cover the account's whole life, so that:

    salary_received == allocated + pending_payouts + remaining_salary - wallet_returned
    total_wallet_balance == wallet_allocated - wallet_returned

It also says what the user still has to set up, whether Run Now has anything to do, and whether
an expected salary has not arrived.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from paysplit.common.errors import ConflictError, NotFoundError
from paysplit.common.schemas import BaseResponse
from paysplit.common.security import mask_identifier
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts import service as collection_service
from paysplit.modules.collection_accounts.schemas import SalaryAccountResponse
from paysplit.modules.kyc import service as kyc_service
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.rules.models import SplitRule
from paysplit.modules.rules.service import FULL_SHARE, active_percentage_total
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits import service as splits_service
from paysplit.modules.splits.router import ExecutionSummary
from paysplit.modules.transactions.router import TransactionSummary
from paysplit.modules.transactions.service import list_transactions, type_totals
from paysplit.modules.users import service as users_service
from paysplit.modules.users.schemas import ProfileResponse
from paysplit.modules.wallets.models import Wallet


class DashboardWallet(BaseResponse):
    id: uuid.UUID
    name: str
    category: str
    balance_kobo: int


RECENT_ITEMS = 5


class DashboardSalaryAccount(BaseResponse):
    status: str
    account_number: str | None
    bank_name: str | None
    account_name: str | None
    retry_allowed: bool


class DashboardPrompt(BaseResponse):
    code: str = Field(
        description="complete_profile, verify_identity, set_up_salary_account, "
        "salary_account_pending, create_split_rule, review_paused_rules, "
        "rules_over_allocated or set_expected_salary_day"
    )
    message: str


class DashboardRunNow(BaseResponse):
    """What POST /splits/preview would offer right now."""

    available: bool
    source: str | None = Field(description="salary or balance; null when there is nothing to split")
    amount_kobo: int = Field(description="Salary payment or leftover balance that would be split")
    blockers: list[str] = Field(description="Why Run Now is not available")


class BalanceSalaryAccount(BaseResponse):
    status: str
    bank_name: str | None
    account_number_masked: str | None


class BalancesResponse(BaseResponse):
    """Ledger balances now. Money in pending payouts is in neither of the two balances."""

    currency: str = "NGN"
    salary_account: BalanceSalaryAccount | None
    remaining_salary_kobo: int = Field(description="Salary account ledger balance")
    wallets: list[DashboardWallet] = Field(description="Wallets that are not archived")
    total_wallet_balance_kobo: int
    pending_payouts_kobo: int = Field(
        description="Payouts still pending or processing; already taken from the salary balance"
    )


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
    salary_awaited_since: date | None = Field(
        description="The latest expected salary date, when no salary has arrived for it"
    )
    salary_account: DashboardSalaryAccount | None
    run_now: DashboardRunNow
    prompts: list[DashboardPrompt] = Field(description="Setup the user still has to do")
    recent_splits: list[ExecutionSummary] = Field(description="Newest first")
    recent_transactions: list[TransactionSummary] = Field(description="Newest first")


def _remaining_salary(session: Session, user: User) -> int:
    try:
        return collection_service.get_salary_balance(session, user=user).balance_kobo
    except NotFoundError:
        return 0  # No salary account yet.


def _salary_account(session: Session, user: User) -> SalaryAccountResponse | None:
    try:
        return collection_service.get_collection_account(session, user=user)
    except NotFoundError:
        return None


def _awaited_since(
    session: Session,
    user: User,
    profile: ProfileResponse | None,
    account: SalaryAccountResponse | None,
) -> date | None:
    """The expected date that passed without salary, or None.

    A payment counts for the expected date nearest to it, so an early salary is not reported as
    missing and last month's late one does not hide this month's. Nothing is awaited from before
    the account that receives it existed.
    """
    if profile is None or profile.expected_salary_day is None:
        return None
    if account is None or account.status != "active":
        return None
    day = profile.expected_salary_day
    expected = users_service.last_expected_salary_date(day, users_service.lagos_today())
    lagos = ZoneInfo("Africa/Lagos")
    if expected < account.created_at.astimezone(lagos).date():
        return None
    previous = users_service.last_expected_salary_date(day, expected - timedelta(days=1))
    first_day = previous + (expected - previous) // 2 + timedelta(days=1)
    arrived = session.scalar(
        select(
            exists().where(
                SalaryPayment.user_id == user.id,
                SalaryPayment.status == "credited",
                SalaryPayment.paid_at >= datetime.combine(first_day, time.min, lagos),
            )
        )
    )
    return None if arrived else expected


def _run_now(session: Session, user: User) -> DashboardRunNow:
    try:
        preview = splits_service.preview_split(session, owner_id=user.id)
    except ConflictError as exc:
        return DashboardRunNow(available=False, source=None, amount_kobo=0, blockers=[exc.code])
    return DashboardRunNow(
        available=not preview["blockers"],
        source=preview["source"],
        amount_kobo=preview["base_amount_kobo"],
        blockers=preview["blockers"],
    )


def _rule_problems(session: Session, user: User) -> list[tuple[str, str]]:
    """Rules the owner should change: lost destinations and percentages above 100%."""
    problems: list[tuple[str, str]] = []
    lost_destination = session.scalar(
        select(
            exists().where(
                SplitRule.user_id == user.id,
                SplitRule.status == "paused",
                or_(
                    SplitRule.wallet_id.in_(
                        select(Wallet.id).where(Wallet.archived_at.is_not(None))
                    ),
                    SplitRule.beneficiary_id.in_(
                        select(Beneficiary.id).where(Beneficiary.removed_at.is_not(None))
                    ),
                ),
            )
        )
    )
    if lost_destination:
        problems.append(
            (
                "review_paused_rules",
                "A split rule is paused because its wallet or beneficiary was removed. "
                "Delete it or choose another destination.",
            )
        )
    total = active_percentage_total(session, user.id)
    if total > FULL_SHARE:
        problems.append(
            (
                "rules_over_allocated",
                f"Your active percentage rules add up to {total / 100:g}%. Rules that no longer "
                "fit are skipped, lowest priority first. Bring the total to 100% or less.",
            )
        )
    return problems


def _prompts(
    session: Session,
    user: User,
    profile: ProfileResponse | None,
    account: SalaryAccountResponse | None,
) -> list[DashboardPrompt]:
    prompts: list[tuple[str, str]] = []
    if profile is None:
        prompts.append(("complete_profile", "Add your country and phone number."))
    kyc = kyc_service.get_status(session, user=user)
    if kyc.overall_status != "approved":
        message = {
            "await_verification": "Your identity check is being reviewed.",
            "restart_kyc": {
                "action_required": "Your identity check needs your attention. Start it again.",
                "reverification_required": "Your verification has expired. Verify again.",
            }.get(kyc.overall_status, "Your identity check did not pass. Start it again."),
        }.get(kyc.next_action, "Verify your identity to receive salary and split it.")
        prompts.append(("verify_identity", message))
    elif account is None or account.retry_allowed:
        prompts.append(("set_up_salary_account", "Set up your salary account."))
    elif account.status != "active":
        prompts.append(("salary_account_pending", "Your salary account is not ready yet."))
    has_rule = session.scalar(
        select(exists().where(SplitRule.user_id == user.id, SplitRule.status == "active"))
    )
    if not has_rule:
        prompts.append(("create_split_rule", "Create and activate a split rule."))
    prompts.extend(_rule_problems(session, user))
    if profile is not None and profile.expected_salary_day is None:
        prompts.append(("set_expected_salary_day", "Set the day you expect your salary."))
    return [DashboardPrompt(code=code, message=message) for code, message in prompts]


def _wallets(session: Session, user: User) -> list[DashboardWallet]:
    return [
        DashboardWallet(id=w.id, name=w.name, category=w.category, balance_kobo=balance)
        for w, balance in session.execute(
            select(Wallet, LedgerAccount.cached_balance)
            .join(LedgerAccount, LedgerAccount.id == Wallet.ledger_account_id)
            .where(Wallet.user_id == user.id, Wallet.archived_at.is_(None))
            .order_by(Wallet.created_at.desc(), Wallet.id.desc())
        )
    ]


def _pending_payouts(totals: dict[tuple[str, str], int]) -> int:
    return totals.get(("beneficiary_transfer", "pending"), 0) + totals.get(
        ("beneficiary_transfer", "processing"), 0
    )


def get_balances(session: Session, *, user: User) -> BalancesResponse:
    """The balance figures of the dashboard on their own."""
    account = _salary_account(session, user)
    wallets = _wallets(session, user)
    return BalancesResponse(
        salary_account=(
            BalanceSalaryAccount(
                status=account.status,
                bank_name=account.bank_name,
                account_number_masked=(
                    mask_identifier(account.account_number) if account.account_number else None
                ),
            )
            if account
            else None
        ),
        remaining_salary_kobo=_remaining_salary(session, user),
        wallets=wallets,
        total_wallet_balance_kobo=sum(w.balance_kobo for w in wallets),
        pending_payouts_kobo=_pending_payouts(type_totals(session, user_id=user.id)),
    )


def get_dashboard(session: Session, *, user: User) -> DashboardResponse:
    totals = type_totals(session, user_id=user.id)
    wallet_allocated = totals.get(("wallet_allocation", "success"), 0)
    beneficiary_paid = totals.get(("beneficiary_transfer", "success"), 0)
    wallets = _wallets(session, user)
    profile = users_service.get_me(session, user=user).profile
    account = _salary_account(session, user)
    recent_splits = splits_service.list_executions(session, owner_id=user.id, limit=RECENT_ITEMS)
    recent = list_transactions(session, user_id=user.id, limit=RECENT_ITEMS)
    return DashboardResponse(
        salary_received_kobo=totals.get(("salary_received", "success"), 0),
        allocated_kobo=wallet_allocated + beneficiary_paid,
        wallet_allocated_kobo=wallet_allocated,
        beneficiary_paid_kobo=beneficiary_paid,
        pending_payouts_kobo=_pending_payouts(totals),
        wallet_returned_kobo=totals.get(("wallet_to_salary", "success"), 0),
        remaining_salary_kobo=_remaining_salary(session, user),
        total_wallet_balance_kobo=sum(w.balance_kobo for w in wallets),
        wallets=wallets,
        expected_salary_day=profile.expected_salary_day if profile else None,
        next_expected_salary_date=profile.next_expected_salary_date if profile else None,
        salary_awaited_since=_awaited_since(session, user, profile, account),
        salary_account=(
            DashboardSalaryAccount.model_validate(account, from_attributes=True)
            if account
            else None
        ),
        run_now=_run_now(session, user),
        prompts=_prompts(session, user, profile, account),
        recent_splits=recent_splits["items"],
        recent_transactions=recent["items"],
    )
