"""PaymentProvider protocol and normalized DTOs (AD-1, INV-13)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

# provider_transfer_id prefix of a payout that was faked and never sent.
MOCK_TRANSFER_ID_PREFIX = "mock_"
# TransferResult.detail of a payout the provider holds until someone approves it.
OTP_REQUIRED_DETAIL = "otp_required: waiting for transfer approval"


class PaymentProviderError(Exception):
    """Typed error raised by payment provider adapters."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        status_code: int = 502,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class VirtualAccountResult:
    """Normalized dedicated virtual account provisioned by a payment provider."""

    provider: str
    provider_customer_id: str | None
    provider_account_id: str
    account_number: str
    bank_name: str
    account_name: str
    currency: str = "NGN"


@dataclass(frozen=True, slots=True)
class PayInWebhookEvent:
    """Normalized pay-in webhook event parsed from a provider callback."""

    provider: str
    event_key: str
    event_type: str
    provider_reference: str
    account_number: str
    amount_kobo: int
    currency: str
    paid_at: datetime
    is_confirmed_pay_in: bool
    raw_metadata: dict[str, Any] = field(default_factory=dict)
    account_reference: str = ""


@dataclass(frozen=True, slots=True)
class BankInfo:
    """Normalized supported bank entry returned by a payment provider."""

    name: str
    code: str
    slug: str
    currency: str = "NGN"
    active: bool = True


@dataclass(frozen=True, slots=True)
class ResolvedAccountResult:
    """Normalized bank account resolution result."""

    account_number: str
    account_name: str
    bank_code: str


@dataclass(frozen=True, slots=True)
class SimulatedPayInEvent:
    """Signed sandbox pay-in webhook payload ready for delivery to /webhooks/payments."""

    provider: str
    headers: dict[str, str]
    raw_body: bytes
    payload: dict[str, Any]
    signature: str


@dataclass(frozen=True, slots=True)
class TransferResult:
    """Normalized provider transfer state; processing means outcome remains uncertain."""

    reference: str
    status: str
    provider_transfer_id: str | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class TransferOutcomeEvent:
    """Authenticated normalized provider transfer event."""

    provider: str
    event_key: str
    event_type: str
    reference: str
    outcome: str
    environment: str | None = None
    amount_kobo: int | None = None
    currency: str | None = None
    provider_transfer_id: str | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProviderRecord:
    """One pay-in or transfer as the provider's own records show it."""

    reference: str
    amount_kobo: int
    currency: str
    # Pay-ins are successful ones only; transfers use the TransferResult statuses.
    status: str
    occurred_at: datetime | None = None
    account_number: str = ""


class PaymentProvider(Protocol):
    """Vendor-agnostic payment provider port (INV-13)."""

    provider_name: str

    def transfer(
        self, *, reference: str, amount_kobo: int, currency: str, routing: dict[str, str]
    ) -> TransferResult: ...

    def verify_transfer(self, *, reference: str) -> TransferResult: ...

    def list_pay_ins(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        """Every successful bank-transfer pay-in in the period, for reconciliation.

        Must be complete: raise PaymentProviderError rather than return part of the period.
        """
        ...

    def list_transfers(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        """Every transfer in the period, complete or an error, like `list_pay_ins`."""
        ...

    def create_virtual_account(
        self,
        *,
        user_id: str,
        email: str,
        first_name: str,
        last_name: str,
        phone: str | None = None,
        account_reference: str | None = None,
        identity: tuple[str, str] | None = None,
    ) -> VirtualAccountResult:
        """Provision a permanent virtual account."""
        ...

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str | None,
    ) -> bool:
        """Verify the provider webhook credential."""
        ...

    def parse_pay_in_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> PayInWebhookEvent:
        """Parse a verified pay-in webhook payload into normalized event fields."""
        ...

    def parse_transfer_webhook(self, *, payload: dict[str, Any]) -> TransferOutcomeEvent:
        """Parse a verified provider payout callback into the normalized outcome port."""
        ...

    def simulate_pay_in(
        self,
        *,
        account_number: str,
        amount_kobo: int,
        currency: str = "NGN",
        reference: str | None = None,
    ) -> SimulatedPayInEvent:
        """Build a signed sandbox pay-in webhook event for non-production environments."""
        ...

    def list_banks(
        self,
        *,
        country: str = "nigeria",
    ) -> list[BankInfo]:
        """List active supported banks for the given country."""
        ...

    def resolve_account(
        self,
        *,
        account_number: str,
        bank_code: str,
    ) -> ResolvedAccountResult:
        """Resolve a bank account number + bank code to the verified account holder name."""
        ...
