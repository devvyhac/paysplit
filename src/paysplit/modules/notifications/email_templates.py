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
