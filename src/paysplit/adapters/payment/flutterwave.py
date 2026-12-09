"""Flutterwave PaymentProvider adapter using sync httpx (AD-2, INV-13)."""

from __future__ import annotations

import hmac
import json
import threading
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from paysplit.adapters.payment.port import (
    BankInfo,
    PayInWebhookEvent,
    PaymentProviderError,
    ResolvedAccountResult,
    SimulatedPayInEvent,
    TransferOutcomeEvent,
    VirtualAccountResult,
)
from paysplit.common.logging import get_logger

logger = get_logger(__name__)

_BANK_CACHE_TTL_SECONDS = 15 * 60.0


def _parse_iso_datetime(value: Any) -> datetime:
    if isinstance(value, str) and value.strip():
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(normalized)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


class FlutterwavePaymentAdapter:
    """Flutterwave v3 virtual accounts, webhooks, bank directory, and resolution."""

    provider_name: str = "flutterwave"

    def parse_transfer_webhook(self, *, payload: dict[str, Any]) -> TransferOutcomeEvent:
        """Normalize transfer callbacks without making a provider request."""
        data = payload.get("data")
        if not isinstance(data, dict):
            raise PaymentProviderError(
                code="INVALID_TRANSFER_EVENT",
                message="Transfer event data is missing.",
                status_code=400,
            )
        reference = str(data.get("reference") or data.get("tx_ref") or "").strip()
        event_type = str(payload.get("event") or payload.get("type") or "transfer.updated")
        status = str(data.get("status") or payload.get("status") or "").casefold()
        outcome_map = {
            "successful": "success",
            "success": "success",
            "completed": "success",
            "failed": "failed",
            "reversed": "reversed",
            "reversal": "reversed",
            "pending": "processing",
            "processing": "processing",
            "new": "processing",
        }
        outcome = outcome_map.get(status)
        if not reference or outcome is None:
            raise PaymentProviderError(
                code="INVALID_TRANSFER_EVENT",
                message="Transfer reference or status is invalid.",
                status_code=400,
            )
        raw_id = data.get("id")
        event_key = str(payload.get("event_id") or f"{reference}:{status}:{raw_id or ''}")
        raw_amount = data.get("amount_kobo")
        if raw_amount is None and data.get("amount") is not None:
            try:
                scaled_amount = Decimal(str(data["amount"])) * 100
                if scaled_amount != scaled_amount.to_integral_value():
                    raise ValueError("amount has fractional kobo")
                amount_kobo = int(scaled_amount)
            except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
                raise PaymentProviderError(
                    code="INVALID_TRANSFER_EVENT",
                    message="Transfer amount is invalid.",
                    status_code=400,
                ) from exc
        else:
            try:
                amount_kobo = int(raw_amount)
            except (ValueError, TypeError, OverflowError) as exc:
                raise PaymentProviderError(
                    code="INVALID_TRANSFER_EVENT",
                    message="Transfer amount is invalid.",
                    status_code=400,
                ) from exc
        if amount_kobo <= 0 or str(data.get("currency") or "").upper() != "NGN":
            raise PaymentProviderError(
                code="INVALID_TRANSFER_EVENT",
                message="Transfer amount or currency is invalid.",
                status_code=400,
            )
        return TransferOutcomeEvent(
            provider=self.provider_name,
            event_key=event_key,
            event_type=event_type,
            reference=reference,
            outcome=outcome,
            environment=self._app_env,
            amount_kobo=amount_kobo,
            currency="NGN",
            provider_transfer_id=str(raw_id) if raw_id is not None else None,
            raw_metadata={"status": status, "event_type": event_type},
        )

    def __init__(
        self,
        *,
        secret_key: str,
        webhook_secret: str = "",
        base_url: str = "https://api.flutterwave.com/v3",
        timeout_seconds: float = 15.0,
        virtual_account_bank_code: str = "",
        app_env: str = "development",
        client: httpx.Client | None = None,
    ) -> None:
        self._secret_key = secret_key
        self._webhook_secret = webhook_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._virtual_account_bank_code = virtual_account_bank_code
        self._app_env = app_env
        self._client = client
        self._bank_cache: dict[str, tuple[float, list[BankInfo]]] = {}
        self._bank_cache_lock = threading.Lock()

    def clear_bank_cache(self) -> None:
        """Clear the in-memory bank list TTL cache."""
        with self._bank_cache_lock:
            self._bank_cache.clear()

    def _headers(self) -> dict[str, str]:
        if not self._secret_key:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_NOT_CONFIGURED",
                message="Flutterwave credentials are not configured.",
                status_code=503,
            )
        return {
            "Authorization": f"Bearer {self._secret_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _signing_secret(self) -> str:
        return self._webhook_secret

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        invalid_client_statuses: frozenset[int] = frozenset(),
        invalid_client_code: str = "PAYMENT_PROVIDER_ERROR",
        invalid_client_message: str = "Payment provider rejected the request.",
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        headers = self._headers()
        try:
            if self._client is not None:
                resp = self._client.request(
                    method,
                    url,
                    headers=headers,
                    json=json_body,
                    params=params,
                    timeout=self._timeout,
                )
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.request(
                        method,
                        url,
                        headers=headers,
                        json=json_body,
                        params=params,
                    )
        except httpx.TimeoutException as exc:
            logger.warning("Flutterwave request timed out for %s %s", method, path)
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider timed out. Please try again.",
                status_code=502,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "Flutterwave transport error for %s %s: %s",
                method,
                path,
                type(exc).__name__,
            )
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider is temporarily unavailable.",
                status_code=502,
                retryable=True,
            ) from exc

        if resp.status_code >= 500:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider returned a server error.",
                status_code=502,
                retryable=True,
            )
        if resp.status_code in invalid_client_statuses:
            raise PaymentProviderError(
                code=invalid_client_code,
                message=invalid_client_message,
                status_code=400,
                retryable=False,
            )
        if resp.status_code >= 400:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider rejected the request.",
                status_code=502,
                retryable=False,
            )

        try:
            data = resp.json(parse_float=Decimal)
        except ValueError as exc:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider returned an invalid response.",
                status_code=502,
                retryable=True,
            ) from exc

        if not isinstance(data, dict) or data.get("status") != "success":
            if invalid_client_statuses:
                raise PaymentProviderError(
                    code=invalid_client_code,
                    message=invalid_client_message,
                    status_code=400,
                    retryable=False,
                )
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider returned an unsuccessful response.",
                status_code=502,
                retryable=False,
            )
        return data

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
        if identity is None or identity[0] not in {"bvn", "nin"} or not account_reference:
            raise PaymentProviderError(
                code="VERIFIED_IDENTITY_REQUIRED",
                message="A verified BVN or NIN is required for permanent salary accounts.",
                status_code=400,
            )
        name = f"{first_name} {last_name}".strip()
        body: dict[str, Any] = {
            "email": email,
            "firstname": first_name,
            "lastname": last_name,
            "narration": name,
            "currency": "NGN",
            "is_permanent": True,
            "tx_ref": account_reference,
            identity[0]: identity[1],
        }
        if phone:
            body["phonenumber"] = phone
        if self._virtual_account_bank_code:
            body["bank_code"] = self._virtual_account_bank_code

        try:
            response = self._request("POST", "/virtual-account-numbers", json_body=body)
        except PaymentProviderError as exc:
            if exc.retryable:
                raise self._invalid_account_response() from exc
            raise
        data = response.get("data")
        if not isinstance(data, dict):
            raise self._invalid_account_response()
        account_number = str(data.get("account_number") or "").strip()
        bank_name = str(data.get("bank_name") or "").strip()
        order_ref = str(data.get("order_ref") or "").strip()
        if (
            len(account_number) != 10
            or not account_number.isascii()
            or not account_number.isdigit()
        ):
            raise self._invalid_account_response()
        if not bank_name or not order_ref or data.get("expiry_date") not in (None, "", "N/A"):
            raise self._invalid_account_response()

        account_name = str(data.get("account_name") or "").strip()
        note = data.get("note")
        if not account_name and isinstance(note, str):
            prefix = "Please make a bank transfer to "
            if note.startswith(prefix):
                account_name = note.removeprefix(prefix).strip()
        if (
            not account_name
            and self._secret_key.startswith("FLWSECK_TEST-")
            and str(data.get("account_status", "")).lower() == "active"
        ):
            # Test mode can return only a mock note for an active account.
            account_name = name
        if not account_name:
            raise self._invalid_account_response()

        return VirtualAccountResult(
            provider=self.provider_name,
            provider_customer_id=None,
            provider_account_id=order_ref,
            account_number=account_number,
            bank_name=bank_name,
            account_name=account_name,
        )

    @staticmethod
    def _invalid_account_response() -> PaymentProviderError:
        return PaymentProviderError(
            code="PROVISIONING_OUTCOME_UNKNOWN",
            message="Could not confirm the Flutterwave account. Contact support before retrying.",
        )

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str | None) -> bool:
        secret = self._signing_secret()
        return bool(
            secret and signature and hmac.compare_digest(secret.encode(), signature.encode())
        )

    def _simulation_enabled(self) -> bool:
        return self._app_env != "production" and (
            not self._secret_key or self._secret_key.startswith("FLWSECK_TEST-")
        )

    def parse_pay_in_webhook(self, *, payload: dict[str, Any]) -> PayInWebhookEvent:
        event_type = str(payload.get("event") or "unknown")
        notice = payload.get("data")
        notice = notice if isinstance(notice, dict) else {}
        transaction_id = str(notice.get("id") or "")
        if not transaction_id or len(transaction_id) > 128:
            raise PaymentProviderError(
                code="INVALID_WEBHOOK_PAYLOAD",
                message="Webhook event is missing a valid transaction identifier.",
                status_code=400,
            )
        successful_transfer = (
            event_type == "charge.completed"
            and notice.get("status") == "successful"
            and notice.get("payment_type") == "bank_transfer"
            and notice.get("currency") == "NGN"
        )
        simulated = (
            successful_transfer and transaction_id.startswith("sim_") and self._simulation_enabled()
        )
        data = notice
        if successful_transfer and not simulated:
            if not transaction_id.isascii() or not transaction_id.isdigit():
                raise PaymentProviderError(
                    code="INVALID_WEBHOOK_PAYLOAD",
                    message="Invalid Flutterwave transaction ID.",
                    status_code=400,
                )
            verified = self._request("GET", f"/transactions/{transaction_id}/verify").get("data")
            if (
                not isinstance(verified, dict)
                or str(verified.get("id")) != transaction_id
                or verified.get("status") != "successful"
                or verified.get("currency") != "NGN"
                or verified.get("payment_type") != "bank_transfer"
                or verified.get("tx_ref") != notice.get("tx_ref")
            ):
                raise PaymentProviderError(
                    code="TRANSACTION_VERIFICATION_FAILED",
                    message="Flutterwave did not verify this bank transfer.",
                    status_code=400,
                )

            data = verified

        amount_kobo = 0
        if successful_transfer:
            try:
                scaled = Decimal(str(data.get("amount"))) * 100
                if (
                    not scaled.is_finite()
                    or not 0 < scaled <= 2**63 - 1
                    or scaled != scaled.to_integral_value()
                ):
                    raise ValueError
                amount_kobo = int(scaled)
            except (InvalidOperation, ValueError) as exc:
                raise PaymentProviderError(
                    code="INVALID_WEBHOOK_PAYLOAD",
                    message="Invalid NGN pay-in amount.",
                    status_code=400,
                ) from exc

        return PayInWebhookEvent(
            provider=self.provider_name,
            event_key=f"{event_type}:{notice.get('status', '')}:{transaction_id}",
            event_type=event_type,
            provider_reference=f"flutterwave:{transaction_id}",
            account_number=str(data.get("account_number") or "") if simulated else "",
            account_reference=(
                str(data.get("tx_ref") or "") if successful_transfer and not simulated else ""
            ),
            amount_kobo=amount_kobo,
            currency="NGN",
            paid_at=_parse_iso_datetime(data.get("created_at")),
            is_confirmed_pay_in=successful_transfer,
        )

    def simulate_pay_in(
        self,
        *,
        account_number: str,
        amount_kobo: int,
        currency: str = "NGN",
        reference: str | None = None,
    ) -> SimulatedPayInEvent:
        if not self._simulation_enabled():
            raise PaymentProviderError(
                code="SIMULATION_FORBIDDEN",
                message="Pay-in simulation requires a sandbox.",
                status_code=403,
            )
        if (
            type(amount_kobo) is not int
            or amount_kobo <= 0
            or not account_number.strip()
            or currency != "NGN"
        ):
            raise PaymentProviderError(
                code="INVALID_SIMULATED_PAY_IN",
                message="An account and positive NGN amount are required.",
                status_code=400,
            )
        signature = self._signing_secret()
        if not signature:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_NOT_CONFIGURED",
                message="Flutterwave webhook secret is not configured.",
                status_code=503,
            )
        payload = {
            "event": "charge.completed",
            "data": {
                "id": "sim_" + (reference or uuid.uuid4().hex),
                "status": "successful",
                "payment_type": "bank_transfer",
                "account_number": account_number.strip(),
                "amount": str(Decimal(amount_kobo) / 100),
                "currency": currency,
                "created_at": datetime.now(UTC).isoformat(),
            },
        }
        return SimulatedPayInEvent(
            provider=self.provider_name,
            headers={"verif-hash": signature, "Content-Type": "application/json"},
            raw_body=json.dumps(payload, separators=(",", ":")).encode(),
            payload=payload,
            signature=signature,
        )

    def list_banks(
        self,
        *,
        country: str = "nigeria",
    ) -> list[BankInfo]:
        """List active supported banks with a 15-minute in-memory TTL cache."""
        normalized_country = country.strip().upper()
        if normalized_country == "NIGERIA":
            normalized_country = "NG"
        if normalized_country != "NG":
            raise PaymentProviderError(
                code="UNSUPPORTED_COUNTRY",
                message="Only Nigerian banks are supported.",
                status_code=400,
            )
        now = time.monotonic()
        with self._bank_cache_lock:
            cached = self._bank_cache.get(normalized_country)
            if cached is not None and cached[0] > now:
                return list(cached[1])

        resp = self._request(
            "GET",
            f"/banks/{normalized_country}",
        )
        raw_banks = resp.get("data")
        if not isinstance(raw_banks, list):
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Flutterwave bank list response was malformed.",
                status_code=502,
                retryable=True,
            )

        banks: list[BankInfo] = []
        for item in raw_banks:
            if not isinstance(item, dict):
                continue
            active = bool(item.get("active", True))
            if not active:
                continue
            name = str(item.get("name") or "").strip()
            code = str(item.get("code") or "").strip()
            if not name or not code:
                continue
            slug = str(item.get("slug") or code).strip()
            currency = str(item.get("currency") or "NGN").strip().upper() or "NGN"
            banks.append(
                BankInfo(
                    name=name,
                    code=code,
                    slug=slug,
                    currency=currency,
                    active=True,
                )
            )

        with self._bank_cache_lock:
            self._bank_cache[normalized_country] = (
                time.monotonic() + _BANK_CACHE_TTL_SECONDS,
                list(banks),
            )
        return banks

    def resolve_account(
        self,
        *,
        account_number: str,
        bank_code: str,
    ) -> ResolvedAccountResult:
        """Resolve a Nigerian bank account number via Flutterwave POST /accounts/resolve."""
        clean_account = account_number.strip()
        clean_bank = bank_code.strip()
        if not clean_account or not clean_bank:
            raise PaymentProviderError(
                code="INVALID_BANK_ACCOUNT",
                message="Account number and bank code are required.",
                status_code=400,
                retryable=False,
            )

        resp = self._request(
            "POST",
            "/accounts/resolve",
            json_body={"account_number": clean_account, "account_bank": clean_bank},
            invalid_client_statuses=frozenset({400, 404, 422}),
            invalid_client_code="INVALID_BANK_ACCOUNT",
            invalid_client_message="Could not resolve bank account details.",
        )
        data = resp.get("data")
        if not isinstance(data, dict):
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Flutterwave account resolution response was malformed.",
                status_code=502,
                retryable=True,
            )

        account_name = str(data.get("account_name") or "").strip()
        resolved_number = str(data.get("account_number") or clean_account).strip()
        if not account_name:
            raise PaymentProviderError(
                code="INVALID_BANK_ACCOUNT",
                message="Could not resolve bank account name.",
                status_code=400,
                retryable=False,
            )

        return ResolvedAccountResult(
            account_number=resolved_number,
            account_name=account_name,
            bank_code=clean_bank,
        )
