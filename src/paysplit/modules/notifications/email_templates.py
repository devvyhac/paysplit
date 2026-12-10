"""Subject, HTML and plain-text bodies for money-event emails."""

from __future__ import annotations

import html
from datetime import UTC, datetime

from paysplit.core.money import Money


def format_amount(money: Money) -> str:
    major, minor = divmod(money.amount_kobo, 100)
    return f"{money.currency} {major:,}.{minor:02d}"


def _format_time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%d %b %Y, %H:%M UTC")


def _render(subject: str, first_name: str, lines: list[str]) -> tuple[str, str, str]:
    paragraphs = [f"Hi {first_name},", *lines]
    body = "".join(f"<p>{html.escape(p)}</p>" for p in paragraphs)
    return subject, body, "\n\n".join(paragraphs)


def render_salary_received(
    *, first_name: str, amount: Money, paid_at: datetime
) -> tuple[str, str, str]:
    value = format_amount(amount)
    return _render(
        f"Salary received: {value}",
        first_name,
        [
            f"We received {value} in your PaySplit salary account on {_format_time(paid_at)}.",
        ],
    )


def render_payout_receipt(
    *,
    first_name: str,
    amount: Money,
    recipient_name: str,
    reference: str,
    paid_at: datetime,
    test_mode: bool,
) -> tuple[str, str, str]:
    value = format_amount(amount)
    lines = [
        "Your payout was successful.",
        f"Amount: {value}",
        f"To: {recipient_name}",
        f"Date: {_format_time(paid_at)}",
        f"Reference: {reference}",
    ]
    if test_mode:
        lines.append("This was a test-mode payout: no money reached a bank account.")
    return _render(f"Payout receipt: {value}", first_name, lines)


def render_payout_failed(
    *,
    first_name: str,
    amount: Money,
    recipient_name: str,
    reference: str,
    reversed_: bool,
) -> tuple[str, str, str]:
    value = format_amount(amount)
    verb = "was reversed" if reversed_ else "failed"
    return _render(
        f"Payout {'reversed' if reversed_ else 'failed'}: {value}",
        first_name,
        [
            f"Your payout of {value} to {recipient_name} {verb}.",
            "The money is back in your PaySplit salary balance. "
            "You can retry the payout from your PaySplit dashboard.",
            f"Reference: {reference}",
        ],
    )


def render_monthly_split_summary(
    *,
    first_name: str,
    month: datetime,
    wallets: Money | None,
    paid: Money | None,
    pending: Money | None,
    returned: Money | None,
    test_mode: bool,
) -> tuple[str, str, str]:
    name = month.strftime("%B %Y")
    lines = [f"Here is what your splits did in {name}."]
    for label, amount in (
        ("Moved to your wallets", wallets),
        ("Paid to your beneficiaries", paid),
        ("Payouts still processing", pending),
        ("Payouts failed or reversed (returned to your salary balance)", returned),
    ):
        if amount is not None:
            lines.append(f"{label}: {format_amount(amount)}")
    if test_mode:
        lines.append("Some payouts were test-mode: no money reached a bank account for them.")
    lines.append("You can turn this monthly summary off in your notification preferences.")
    return _render(f"Your split summary for {name}", first_name, lines)


def render_account_closed(*, first_name: str, closed_at: datetime) -> tuple[str, str, str]:
    return _render(
        "Your PaySplit account is closed",
        first_name,
        [
            f"Your account was closed on {_format_time(closed_at)}. You can no longer sign in.",
            "We keep your financial records as required.",
            "Ask your employer to stop paying into your PaySplit salary account.",
            "If you did not close your account, contact PaySplit support now.",
        ],
    )


def render_closed_account_funds(*, first_name: str, amount: Money) -> tuple[str, str, str]:
    value = format_amount(amount)
    return _render(
        f"Money received for your closed account: {value}",
        first_name,
        [
            f"{value} reached your PaySplit salary account after it was closed.",
            "It has not been split or sent anywhere. We are holding it for you.",
            "Contact PaySplit support to have it returned, and ask the sender to stop "
            "paying into this account.",
        ],
    )
