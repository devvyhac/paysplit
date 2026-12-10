"""Paystack PaymentProvider adapter using sync httpx (AD-2, INV-13)."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from paysplit.adapters.payment.port import (
    MOCK_TRANSFER_ID_PREFIX,
    OTP_REQUIRED_DETAIL,
    BankInfo,
    PayInWebhookEvent,
    PaymentProviderError,
    ProviderRecord,
    ResolvedAccountResult,
    SimulatedPayInEvent,
    TransferOutcomeEvent,
    TransferResult,
    VirtualAccountResult,
)
from paysplit.common.logging import get_logger

logger = get_logger(__name__)

SIGNATURE_HEADER = "x-paystack-signature"
SIMULATED_REFERENCE_PREFIX = "sim_"
_PAY_IN_CHANNELS = frozenset({"dedicated_nuban", "bank_transfer"})
_BANK_CACHE_TTL_SECONDS = 15 * 60.0
_TEST_BANK = "test-bank"
_LIVE_DEFAULT_BANK = "wema-bank"
_PAGE_SIZE = 100
_MAX_PAGES = 100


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


# Paystack transfer statuses -> our lifecycle. Anything unrecognised stays "processing" so a
# reserved payout is verified again later instead of being released or settled on a guess.
_TRANSFER_STATUS = {
    "success": "success",
    "failed": "failed",
    "rejected": "failed",
    "blocked": "failed",
    "abandoned": "failed",
    "reversed": "reversed",
}


def _positive_kobo(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= 2**63 - 1:
        return None
    return value


class PaystackPaymentAdapter:
    """Paystack dedicated virtual accounts, webhooks, bank directory, and resolution."""

    provider_name: str = "paystack"

    def __init__(
        self,
        *,
        secret_key: str,
        webhook_secret: str = "",
        base_url: str = "https://api.paystack.co",
        timeout_seconds: float = 15.0,
        preferred_bank: str = "",
        app_env: str = "development",
        resolve_accounts_locally: bool = False,
        client: httpx.Client | None = None,
    ) -> None:
        self._secret_key = secret_key
        self._webhook_secret = webhook_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._preferred_bank = preferred_bank.strip()
        self._app_env = app_env
        self._resolve_locally = resolve_accounts_locally
        self._client = client
        self._bank_cache: dict[str, tuple[float, list[BankInfo]]] = {}
        self._bank_cache_lock = threading.Lock()

    # ------------------------------------------------------------------ plumbing

    def clear_bank_cache(self) -> None:
        """Clear the in-memory bank list TTL cache."""
        with self._bank_cache_lock:
            self._bank_cache.clear()

    @property
    def test_mode(self) -> bool:
        """A sandbox key outside production; anything else, including no key, is not."""
        return self._app_env != "production" and self._secret_key.startswith("sk_test_")

    def _headers(self) -> dict[str, str]:
        if not self._secret_key:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_NOT_CONFIGURED",
                message="Paystack credentials are not configured.",
                status_code=503,
            )
        return {
            "Authorization": f"Bearer {self._secret_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _signing_secret(self) -> str:
        # Paystack signs webhooks with the merchant secret key; an override is optional.
        return self._webhook_secret or self._secret_key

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
                        method, url, headers=headers, json=json_body, params=params
                    )
        except httpx.TimeoutException as exc:
            logger.warning("Paystack request timed out for %s %s", method, path)
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider timed out. Please try again.",
                status_code=502,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "Paystack transport error for %s %s: %s", method, path, type(exc).__name__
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
            )
        if resp.status_code >= 400:
            logger.warning("Paystack rejected %s %s with HTTP %s", method, path, resp.status_code)
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider rejected the request.",
                status_code=502,
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider returned an invalid response.",
                status_code=502,
                retryable=True,
            ) from exc
        if not isinstance(data, dict) or data.get("status") is not True:
            if invalid_client_statuses:
                raise PaymentProviderError(
                    code=invalid_client_code,
                    message=invalid_client_message,
                    status_code=400,
                )
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider returned an unsuccessful response.",
                status_code=502,
            )
        return data

    # ------------------------------------------------------- virtual accounts

    @staticmethod
    def _unconfirmed_account() -> PaymentProviderError:
        return PaymentProviderError(
            code="PROVISIONING_OUTCOME_UNKNOWN",
            message=(
                "Could not confirm the Paystack account yet. Try again in about 10 minutes, "
                "and contact support if it keeps failing."
            ),
        )

    def _dva_bank(self) -> str:
        if self._preferred_bank:
            return self._preferred_bank
        return _TEST_BANK if self._secret_key.startswith("sk_test_") else _LIVE_DEFAULT_BANK

    def _normalize_account(
        self, data: Any, *, customer_code: str, fallback_name: str
    ) -> VirtualAccountResult:
        if not isinstance(data, dict):
            raise self._unconfirmed_account()
        account_number = str(data.get("account_number") or "").strip()
        bank = data.get("bank")
        bank_name = str((bank.get("name") if isinstance(bank, dict) else "") or "").strip()
        account_id = str(data.get("id") or "").strip()
        if (
            len(account_number) != 10
            or not account_number.isascii()
            or not account_number.isdigit()
            or not bank_name
            or not account_id
            or data.get("active") is False
        ):
            raise self._unconfirmed_account()
        account_name = str(data.get("account_name") or "").strip() or fallback_name
        if not account_name:
            raise self._unconfirmed_account()
        return VirtualAccountResult(
            provider=self.provider_name,
            provider_customer_id=customer_code,
            provider_account_id=account_id,
            account_number=account_number,
            bank_name=bank_name,
            account_name=account_name,
            currency=str(data.get("currency") or "NGN").upper(),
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
        """Create (or reuse) a Paystack customer and assign one dedicated virtual account.

        The customer call is idempotent by email and an already-assigned account is read
        back before assigning, so retrying after an unconfirmed response cannot create a
        second account. BVN/NIN is not sent to Paystack.
        """
        del identity, account_reference
        fallback_name = f"{first_name} {last_name}".strip()
        customer_body: dict[str, Any] = {
            "email": email,
            "first_name": first_name,
            "last_name": last_name,
            "metadata": {"user_id": user_id},
        }
        if phone:
            customer_body["phone"] = phone
        customer = self._request("POST", "/customer", json_body=customer_body).get("data")
        customer_code = str((customer or {}).get("customer_code") or "").strip()
        customer_id = (customer or {}).get("id")
        if not isinstance(customer, dict) or not customer_code or customer_id is None:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack did not return a customer.",
                status_code=502,
            )

        existing = self._request(
            "GET",
            "/dedicated_account",
            params={"customer": customer_id, "active": "true"},
        ).get("data")
        if isinstance(existing, list) and existing:
            return self._normalize_account(
                existing[0], customer_code=customer_code, fallback_name=fallback_name
            )

        try:
            assigned = self._request(
                "POST",
                "/dedicated_account",
                json_body={"customer": customer_code, "preferred_bank": self._dva_bank()},
            ).get("data")
        except PaymentProviderError as exc:
            if exc.retryable:
                # Timeout or 5xx: Paystack may have assigned the account anyway.
                raise self._unconfirmed_account() from exc
            raise
        return self._normalize_account(
            assigned, customer_code=customer_code, fallback_name=fallback_name
        )

    # --------------------------------------------------------------- webhooks

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str | None) -> bool:
        """Verify the x-paystack-signature HMAC-SHA512 over the raw request bytes."""
        secret = self._signing_secret()
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode(), raw_body, hashlib.sha512).hexdigest()
        return hmac.compare_digest(expected, signature.strip().lower())

    def parse_pay_in_webhook(self, *, payload: dict[str, Any]) -> PayInWebhookEvent:
        event_type = str(payload.get("event") or "unknown")
        notice = payload.get("data")
        notice = notice if isinstance(notice, dict) else {}
        transaction_id = str(notice.get("id") or "").strip()
        reference = str(notice.get("reference") or "").strip()
        if not transaction_id or len(transaction_id) > 128 or not reference or len(reference) > 100:
            raise PaymentProviderError(
                code="INVALID_WEBHOOK_PAYLOAD",
                message="Webhook event is missing a valid transaction identifier.",
                status_code=400,
            )
        channel = str(notice.get("channel") or "").lower()
        confirmed = (
            event_type == "charge.success"
            and str(notice.get("status") or "").lower() == "success"
            and channel in _PAY_IN_CHANNELS
            and str(notice.get("currency") or "").upper() == "NGN"
        )
        simulated = (
            confirmed and reference.startswith(SIMULATED_REFERENCE_PREFIX) and self.test_mode
        )
        data = notice
        if confirmed and not simulated:
            data = self._verify_transaction(reference, notice)

        amount_kobo = 0
        if confirmed:
            parsed = _positive_kobo(data.get("amount"))
            if parsed is None:
                raise PaymentProviderError(
                    code="INVALID_WEBHOOK_PAYLOAD",
                    message="Invalid NGN pay-in amount.",
                    status_code=400,
                )
            amount_kobo = parsed

        account_number = self._receiver_account(data) or self._receiver_account(notice)
        return PayInWebhookEvent(
            provider=self.provider_name,
            event_key=f"{event_type}:{transaction_id}",
            event_type=event_type,
            provider_reference=f"paystack:{reference}",
            account_number=account_number if confirmed else "",
            amount_kobo=amount_kobo,
            currency="NGN",
            paid_at=_parse_iso_datetime(data.get("paid_at") or data.get("created_at")),
            is_confirmed_pay_in=confirmed,
            raw_metadata={"channel": channel, "status": str(notice.get("status") or "")},
        )

    @staticmethod
    def _receiver_account(data: dict[str, Any]) -> str:
        authorization = data.get("authorization")
        dedicated = data.get("dedicated_account")
        metadata = data.get("metadata")
        for source, key in (
            (authorization, "receiver_bank_account_number"),
            (dedicated, "account_number"),
            (metadata, "receiver_account_number"),
        ):
            if isinstance(source, dict) and source.get(key):
                return str(source[key]).strip()
        return ""

    def _verify_transaction(self, reference: str, notice: dict[str, Any]) -> dict[str, Any]:
        verified = self._request("GET", f"/transaction/verify/{quote(reference, safe='')}").get(
            "data"
        )
        if (
            not isinstance(verified, dict)
            or str(verified.get("reference")) != reference
            or str(verified.get("status")).lower() != "success"
            or str(verified.get("currency")).upper() != "NGN"
            or verified.get("amount") != notice.get("amount")
            or str(verified.get("id")) != str(notice.get("id"))
        ):
            raise PaymentProviderError(
                code="TRANSACTION_VERIFICATION_FAILED",
                message="Paystack did not verify this bank transfer.",
                status_code=400,
            )
        return verified

    def parse_transfer_webhook(self, *, payload: dict[str, Any]) -> TransferOutcomeEvent:
        """Normalize transfer callbacks without making a provider request."""
        data = payload.get("data")
        if not isinstance(data, dict):
            raise PaymentProviderError(
                code="INVALID_TRANSFER_EVENT",
                message="Transfer event data is missing.",
                status_code=400,
            )
        event_type = str(payload.get("event") or "")
        reference = str(data.get("reference") or "").strip()
        outcome = {
            "transfer.success": "success",
            "transfer.failed": "failed",
            "transfer.reversed": "reversed",
        }.get(event_type)
        amount_kobo = _positive_kobo(data.get("amount"))
        if (
            not reference
            or outcome is None
            or amount_kobo is None
            or str(data.get("currency") or "").upper() != "NGN"
        ):
            raise PaymentProviderError(
                code="INVALID_TRANSFER_EVENT",
                message="Transfer reference, event, amount or currency is invalid.",
                status_code=400,
            )
        raw_id = data.get("id")
        return TransferOutcomeEvent(
            provider=self.provider_name,
            event_key=f"{event_type}:{raw_id or reference}",
            event_type=event_type,
            reference=reference,
            outcome=outcome,
            environment=self._app_env,
            amount_kobo=amount_kobo,
            currency="NGN",
            provider_transfer_id=str(raw_id) if raw_id is not None else None,
            raw_metadata={"event_type": event_type, "status": str(data.get("status") or "")},
        )

    def simulate_pay_in(
        self,
        *,
        account_number: str,
        amount_kobo: int,
        currency: str = "NGN",
        reference: str | None = None,
    ) -> SimulatedPayInEvent:
        if not self.test_mode:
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
        secret = self._signing_secret()
        if not secret:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_NOT_CONFIGURED",
                message="Paystack signing secret is not configured.",
                status_code=503,
            )
        ref = SIMULATED_REFERENCE_PREFIX + (reference or uuid.uuid4().hex)
        payload = {
            "event": "charge.success",
            "data": {
                "id": int(uuid.uuid4().int % 10**12),
                "reference": ref,
                "status": "success",
                "channel": "dedicated_nuban",
                "amount": amount_kobo,
                "currency": currency,
                "paid_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                "authorization": {
                    "channel": "dedicated_nuban",
                    "receiver_bank_account_number": account_number.strip(),
                },
            },
        }
        raw_body = json.dumps(payload, separators=(",", ":")).encode()
        signature = hmac.new(secret.encode(), raw_body, hashlib.sha512).hexdigest()
        return SimulatedPayInEvent(
            provider=self.provider_name,
            headers={SIGNATURE_HEADER: signature, "Content-Type": "application/json"},
            raw_body=raw_body,
            payload=payload,
            signature=signature,
        )

    # --------------------------------------------------------------- transfers

    def _transfer_result(self, reference: str, data: Any) -> TransferResult:
        if not isinstance(data, dict):
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack transfer response was malformed.",
                status_code=502,
                retryable=True,
            )
        raw_status = str(data.get("status") or "").lower()
        status = _TRANSFER_STATUS.get(raw_status, "processing")
        detail = raw_status or None
        if raw_status == "otp":
            # Paystack still holds the transfer and can send it once the OTP is confirmed, so
            # it is not a failure: releasing the money here could pay the beneficiary twice.
            detail = OTP_REQUIRED_DETAIL
        raw_id = data.get("id")
        returned_ref = str(data.get("reference") or reference)
        return TransferResult(
            reference=returned_ref,
            status=status,
            provider_transfer_id=str(raw_id) if raw_id is not None else None,
            detail=detail,
        )

    def _create_recipient(self, routing: dict[str, str]) -> str:
        account_number = str(routing.get("account_number") or "").strip()
        bank_code = str(routing.get("bank_code") or "").strip()
        if not account_number or not bank_code:
            raise PaymentProviderError(
                code="INVALID_BANK_ACCOUNT",
                message="Bank code and account number are required for a transfer.",
                status_code=400,
            )
        resp = self._request(
            "POST",
            "/transferrecipient",
            json_body={
                "type": "nuban",
                "name": str(routing.get("account_name") or "PaySplit beneficiary")[:100],
                "account_number": account_number,
                "bank_code": bank_code,
                "currency": "NGN",
            },
            invalid_client_statuses=frozenset({400, 422}),
            invalid_client_code="INVALID_BANK_ACCOUNT",
            invalid_client_message="Paystack rejected the beneficiary bank details.",
        )
        data = resp.get("data")
        code = str(data.get("recipient_code") or "") if isinstance(data, dict) else ""
        if not code:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack did not return a transfer recipient.",
                status_code=502,
            )
        return code

    def transfer(
        self, *, reference: str, amount_kobo: int, currency: str, routing: dict[str, str]
    ) -> TransferResult:
        """Send money to a bank account: create (or reuse) a recipient, then POST /transfer.

        The reference is our idempotency key. A transport failure after this call may mean the
        transfer was accepted, so callers must verify by reference rather than resubmit.
        """
        if currency != "NGN" or type(amount_kobo) is not int or amount_kobo <= 0:
            raise PaymentProviderError(
                code="INVALID_TRANSFER",
                message="Transfers need a positive NGN amount.",
                status_code=400,
            )
        recipient = routing.get("recipient_code") or self._create_recipient(routing)
        try:
            resp = self._request(
                "POST",
                "/transfer",
                json_body={
                    "source": "balance",
                    "amount": amount_kobo,
                    "recipient": recipient,
                    "reference": reference,
                    "reason": "PaySplit salary split",
                },
                invalid_client_statuses=frozenset({400, 422}),
                invalid_client_code="TRANSFER_REJECTED",
                invalid_client_message="Paystack rejected the transfer.",
            )
        except PaymentProviderError as exc:
            if exc.code == "TRANSFER_REJECTED":
                # A definite 4xx (e.g. insufficient balance, bad recipient): nothing was sent.
                return TransferResult(reference, "failed", None, "rejected_by_provider")
            raise
        return self._transfer_result(reference, resp.get("data"))

    def verify_transfer(self, *, reference: str) -> TransferResult:
        """Look a transfer up by our reference via GET /transfer/verify/:reference."""
        resp = self._request(
            "GET",
            f"/transfer/verify/{quote(reference, safe='')}",
            invalid_client_statuses=frozenset({400, 404}),
            invalid_client_code="TRANSFER_NOT_FOUND",
            invalid_client_message="Paystack has no transfer with this reference.",
        )
        return self._transfer_result(reference, resp.get("data"))

    # --------------------------------------------------------- reconciliation

    def list_pay_ins(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        """Successful bank-transfer transactions via GET /transaction (card payments are not
        salary and are left out)."""
        records = []
        for item in self._list_all("/transaction", since, until, {"status": "success"}):
            if (
                str(item.get("status") or "").lower() != "success"
                or str(item.get("channel") or "").lower() not in _PAY_IN_CHANNELS
                or str(item.get("currency") or "").upper() != "NGN"
            ):
                continue
            records.append(
                self._record(
                    item,
                    status="success",
                    when=("paid_at", "paidAt", "created_at", "createdAt"),
                    account_number=self._receiver_account(item),
                )
            )
        return records

    def list_transfers(self, *, since: datetime, until: datetime) -> list[ProviderRecord]:
        """Transfers via GET /transfer, with statuses mapped like a verification."""
        return [
            self._record(
                item,
                status=_TRANSFER_STATUS.get(str(item.get("status") or "").lower(), "processing"),
                when=("createdAt", "created_at"),
            )
            for item in self._list_all("/transfer", since, until, {})
            if str(item.get("currency") or "").upper() == "NGN"
        ]

    def _list_all(
        self, path: str, since: datetime, until: datetime, params: dict[str, Any]
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, _MAX_PAGES + 1):
            resp = self._request(
                "GET",
                path,
                params=params
                | {
                    "perPage": _PAGE_SIZE,
                    "page": page,
                    "from": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "to": until.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
            )
            data = resp.get("data")
            if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
                raise self._malformed_list()
            items.extend(data)
            meta = resp.get("meta")
            pages = meta.get("pageCount") if isinstance(meta, dict) else None
            last = page >= pages if isinstance(pages, int) else len(data) < _PAGE_SIZE
            if last or not data:
                return items
        # Part of a period would make every record left out look missing at the provider.
        raise PaymentProviderError(
            code="RECONCILIATION_RANGE_TOO_LARGE",
            message="Too many provider records. Choose a later start date.",
        )

    @staticmethod
    def _malformed_list() -> PaymentProviderError:
        return PaymentProviderError(
            code="PAYMENT_PROVIDER_ERROR",
            message="Paystack record list response was malformed.",
        )

    def _record(
        self,
        item: dict[str, Any],
        *,
        status: str,
        when: tuple[str, ...],
        account_number: str = "",
    ) -> ProviderRecord:
        reference = str(item.get("reference") or "").strip()
        amount_kobo = _positive_kobo(item.get("amount"))
        if not reference or amount_kobo is None:
            # Dropping the record would make our matching one look missing at the provider.
            raise self._malformed_list()
        raw_time = next((item[key] for key in when if item.get(key)), None)
        return ProviderRecord(
            reference=reference,
            amount_kobo=amount_kobo,
            currency="NGN",
            status=status,
            occurred_at=_parse_iso_datetime(raw_time) if raw_time else None,
            account_number=account_number,
        )

    # ------------------------------------------------------- banks / resolve

    def list_banks(self, *, country: str = "nigeria") -> list[BankInfo]:
        """List active supported banks with a 15-minute in-memory TTL cache."""
        normalized = country.strip().lower() or "nigeria"
        if normalized in {"ng", "nigeria"}:
            normalized = "nigeria"
        else:
            raise PaymentProviderError(
                code="UNSUPPORTED_COUNTRY",
                message="Only Nigerian banks are supported.",
                status_code=400,
            )
        now = time.monotonic()
        with self._bank_cache_lock:
            cached = self._bank_cache.get(normalized)
            if cached is not None and cached[0] > now:
                return list(cached[1])

        resp = self._request(
            "GET",
            "/bank",
            params={"country": normalized, "use_cursor": "false", "perPage": 200},
        )
        raw_banks = resp.get("data")
        if not isinstance(raw_banks, list):
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack bank list response was malformed.",
                status_code=502,
                retryable=True,
            )
        banks: list[BankInfo] = []
        for item in raw_banks:
            if not isinstance(item, dict) or not bool(item.get("active", True)):
                continue
            if item.get("is_deleted"):
                continue
            name = str(item.get("name") or "").strip()
            code = str(item.get("code") or "").strip()
            if not name or not code:
                continue
            banks.append(
                BankInfo(
                    name=name,
                    code=code,
                    slug=str(item.get("slug") or code).strip(),
                    currency=str(item.get("currency") or "NGN").strip().upper() or "NGN",
                    active=True,
                )
            )
        with self._bank_cache_lock:
            self._bank_cache[normalized] = (
                time.monotonic() + _BANK_CACHE_TTL_SECONDS,
                list(banks),
            )
        return banks

    def resolve_account(self, *, account_number: str, bank_code: str) -> ResolvedAccountResult:
        """Resolve a Nigerian bank account via Paystack GET /bank/resolve."""
        clean_account = account_number.strip()
        clean_bank = bank_code.strip()
        if not clean_account or not clean_bank:
            raise PaymentProviderError(
                code="INVALID_BANK_ACCOUNT",
                message="Account number and bank code are required.",
                status_code=400,
            )
        if self._resolve_locally:
            # Paystack test keys allow only 3 live resolves a day, so sandbox runs skip the call.
            if not (
                clean_account.isascii() and clean_account.isdigit() and len(clean_account) == 10
            ):
                raise PaymentProviderError(
                    code="INVALID_BANK_ACCOUNT",
                    message="Provide a 10-digit account number.",
                    status_code=400,
                )
            return ResolvedAccountResult(
                account_number=clean_account,
                account_name=f"Test Account {clean_account[-4:]}",
                bank_code=clean_bank,
            )
        resp = self._request(
            "GET",
            "/bank/resolve",
            params={"account_number": clean_account, "bank_code": clean_bank},
            invalid_client_statuses=frozenset({400, 404, 422}),
            invalid_client_code="INVALID_BANK_ACCOUNT",
            invalid_client_message="Could not resolve bank account details.",
        )
        data = resp.get("data")
        if not isinstance(data, dict):
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack account resolution response was malformed.",
                status_code=502,
                retryable=True,
            )
        account_name = str(data.get("account_name") or "").strip()
        if not account_name:
            raise PaymentProviderError(
                code="INVALID_BANK_ACCOUNT",
                message="Could not resolve bank account name.",
                status_code=400,
            )
        return ResolvedAccountResult(
            account_number=str(data.get("account_number") or clean_account).strip(),
            account_name=account_name,
            bank_code=clean_bank,
        )


class MockTransferPaystackAdapter(PaystackPaymentAdapter):
    """Test-mode payouts that succeed without calling Paystack; everything else stays real.

    Selected by PAYSTACK_MOCK_TRANSFERS. The provider name stays "paystack" because the worker
    rejects transfers reserved for another provider.
    """

    def transfer(
        self, *, reference: str, amount_kobo: int, currency: str, routing: dict[str, str]
    ) -> TransferResult:
        return self._mocked(reference)

    def verify_transfer(self, *, reference: str) -> TransferResult:
        return self._mocked(reference)

    def _mocked(self, reference: str) -> TransferResult:
        return TransferResult(
            reference, "success", f"{MOCK_TRANSFER_ID_PREFIX}{reference}", "mocked"
        )
