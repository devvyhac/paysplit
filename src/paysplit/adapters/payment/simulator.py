"""Local-only payment adapter for development and demos."""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from paysplit.adapters.payment.port import (
    BankInfo,
    PayInWebhookEvent,
    PaymentProviderError,
    ProviderRecord,
    ResolvedAccountResult,
    SimulatedPayInEvent,
    TransferResult,
    VirtualAccountResult,
)

SIMULATOR_PROVIDER = "simulator"
_BANKS = (
    BankInfo("Access Bank", "044", "access-bank"),
    BankInfo("First Bank of Nigeria", "011", "first-bank-of-nigeria"),
    BankInfo("Guaranty Trust Bank", "058", "guaranty-trust-bank"),
    BankInfo("Zenith Bank", "057", "zenith-bank"),
)


class SimulatedPaymentAdapter:
    """Provision synthetic numbers and resolve bank details without network I/O."""

    provider_name = SIMULATOR_PROVIDER

    def __init__(self, outcomes: Mapping[str, str] | None = None) -> None:
        # Tests may script deterministic outcomes by stable reference. Default success.
        self.outcomes = dict(outcomes or {})
        self.accepted: dict[str, str] = {}
        self.calls: list[str] = []

    def transfer(
        self, *, reference: str, amount_kobo: int, currency: str, routing: dict[str, str]
    ) -> TransferResult:
        del amount_kobo, currency, routing
        self.calls.append("transfer")
        status = self.outcomes.get(reference, "success")
        provider_id = self.accepted.setdefault(reference, f"sim_{reference}")
        if status == "timeout":
            raise TimeoutError("simulated timeout after provider acceptance")
        if status == "delayed":
            return TransferResult(reference, "processing", provider_id, "confirmation delayed")
        if status not in {"success", "failed"}:
            return TransferResult(reference, "processing", provider_id, "outcome unknown")
        return TransferResult(reference, status, provider_id)

    def verify_transfer(self, *, reference: str) -> TransferResult:
        self.calls.append("verify_transfer")
        status = self.outcomes.get(reference, "success")
        if status in {"timeout", "delayed"}:
            # One verification resolves a timeout/delay to success deterministically.
            self.outcomes[reference] = "success"
            status = "success"
        provider_id = self.accepted.setdefault(reference, f"sim_{reference}")
        return TransferResult(
            reference, status if status in {"success", "failed"} else "processing", provider_id
        )

    def list_pay_ins(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        raise self._no_records()

    def list_transfers(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        raise self._no_records()

    @staticmethod
    def _no_records() -> PaymentProviderError:
        return PaymentProviderError(
            code="RECONCILIATION_UNSUPPORTED",
            message="The payment simulator keeps no records to compare with.",
        )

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
        return VirtualAccountResult(
            provider=self.provider_name,
            provider_customer_id=None,
            provider_account_id=account_reference or user_id,
            account_number=f"9{secrets.randbelow(10**9):09d}",
            bank_name="PaySplit Simulation",
            account_name=f"{first_name} {last_name}",
        )

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str | None) -> bool:
        return False

    def parse_pay_in_webhook(self, *, payload: dict[str, Any]) -> PayInWebhookEvent:
        raise self._callback_disabled()

    def simulate_pay_in(
        self,
        *,
        account_number: str,
        amount_kobo: int,
        currency: str = "NGN",
        reference: str | None = None,
    ) -> SimulatedPayInEvent:
        raise self._callback_disabled()

    @staticmethod
    def _callback_disabled() -> PaymentProviderError:
        return PaymentProviderError(
            code="SIMULATOR_CALLBACK_DISABLED",
            message="Simulated pay-ins use the admin pay-in endpoint.",
            status_code=400,
        )

    def list_banks(self, *, country: str = "nigeria") -> list[BankInfo]:
        return list(_BANKS) if country.casefold() == "nigeria" else []

    def resolve_account(self, *, account_number: str, bank_code: str) -> ResolvedAccountResult:
        bank = next((bank for bank in _BANKS if bank.code == bank_code), None)
        if (
            bank is None
            or len(account_number) != 10
            or not (account_number.isascii() and account_number.isdigit())
        ):
            raise PaymentProviderError(
                code="ACCOUNT_RESOLUTION_FAILED",
                message="Provide a supported bank and a 10-digit account number.",
                status_code=400,
            )
        return ResolvedAccountResult(
            account_number=account_number,
            account_name=f"Simulated Account {account_number[-4:]}",
            bank_code=bank.code,
        )
