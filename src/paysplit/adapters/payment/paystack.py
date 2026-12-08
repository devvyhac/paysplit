"""Paystack PaymentProvider adapter using sync httpx + HMAC-SHA512 (AD-2, INV-13)."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from paysplit.adapters.payment.port import (
    PayInWebhookEvent,
    PaymentProviderError,
    SimulatedPayInEvent,
    VirtualAccountResult,
)
from paysplit.common.logging import get_logger

logger = get_logger(__name__)

_PAY_IN_CHANNELS = frozenset({"dedicated_nuban", "bank_transfer", ""})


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


class PaystackPaymentAdapter:
    """Paystack dedicated virtual account, webhook verification, and sandbox simulation adapter."""

    provider_name: str = "paystack"

    def __init__(
        self,
        *,
        secret_key: str,
        webhook_secret: str = "",
        base_url: str = "https://api.paystack.co",
        timeout_seconds: float = 15.0,
        preferred_bank: str = "test-bank",
        app_env: str = "development",
        client: httpx.Client | None = None,
    ) -> None:
        self._secret_key = secret_key
        self._webhook_secret = webhook_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._preferred_bank = preferred_bank
        self._app_env = app_env
        self._client = client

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
        return self._webhook_secret or self._secret_key

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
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
                    timeout=self._timeout,
                )
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.request(
                        method,
                        url,
                        headers=headers,
                        json=json_body,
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
                "Paystack transport error for %s %s: %s",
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
        if resp.status_code >= 400:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Payment provider rejected the request.",
                status_code=502,
                retryable=False,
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

        if not isinstance(data, dict) or data.get("status") is False:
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
    ) -> VirtualAccountResult:
        """Create or fetch a Paystack customer and assign a dedicated virtual account."""
        customer_payload: dict[str, Any] = {
            "email": email,
            "first_name": first_name,
            "last_name": last_name,
            "metadata": {"user_id": user_id},
        }
        if phone:
            customer_payload["phone"] = phone

        customer_resp = self._request("POST", "/customer", json_body=customer_payload)
        customer_data = customer_resp.get("data")
        if not isinstance(customer_data, dict):
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack customer response was malformed.",
                status_code=502,
            )
        customer_code = str(customer_data.get("customer_code") or "").strip()
        if not customer_code:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack did not return a customer code.",
                status_code=502,
            )

        dva_payload: dict[str, Any] = {
            "customer": customer_code,
            "preferred_bank": self._preferred_bank,
        }
        dva_resp = self._request("POST", "/dedicated_account", json_body=dva_payload)
        dva_data = dva_resp.get("data")
        if not isinstance(dva_data, dict):
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack virtual account response was malformed.",
                status_code=502,
            )

        account_number = str(dva_data.get("account_number") or "").strip()
        if not account_number:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_ERROR",
                message="Paystack did not return a virtual account number.",
                status_code=502,
            )

        bank_obj = dva_data.get("bank") if isinstance(dva_data.get("bank"), dict) else {}
        bank_name = str(bank_obj.get("name") or dva_data.get("bank_name") or "Paystack Bank")
        account_name = str(
            dva_data.get("account_name") or f"{first_name} {last_name}".strip()
        )
        provider_account_id = str(dva_data.get("id") or dva_data.get("account_id") or "")
        currency = str(dva_data.get("currency") or "NGN").upper()

        return VirtualAccountResult(
            provider=self.provider_name,
            provider_customer_id=customer_code,
            provider_account_id=provider_account_id,
            account_number=account_number,
            bank_name=bank_name,
            account_name=account_name,
            currency=currency,
        )

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str | None,
    ) -> bool:
        """Verify Paystack HMAC-SHA512 signature on raw request bytes."""
        secret = self._signing_secret()
        if not secret or not signature:
            return False
        expected = hmac.new(
            secret.encode("utf-8"),
            raw_body,
            hashlib.sha512,
        ).hexdigest()
        return hmac.compare_digest(expected.lower(), signature.strip().lower())

    def parse_pay_in_webhook(
        self,
        *,
        payload: dict[str, Any],
    ) -> PayInWebhookEvent:
        """Normalize a Paystack charge.success webhook payload."""
        event_type = str(payload.get("event") or "").strip()
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        authorization = (
            data.get("authorization") if isinstance(data.get("authorization"), dict) else {}
        )
        metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}

        provider_reference = str(data.get("reference") or "").strip()
        raw_event_id = payload.get("id") or data.get("id")
        event_key = (
            str(raw_event_id).strip()
            if raw_event_id is not None and str(raw_event_id).strip()
            else f"{event_type}:{provider_reference}"
        )
        if not event_key or event_key == ":":
            raise PaymentProviderError(
                code="INVALID_WEBHOOK_PAYLOAD",
                message="Webhook event is missing an identifier.",
                status_code=400,
            )

        status = str(data.get("status") or "").strip().lower()
        channel = str(data.get("channel") or "").strip().lower()
        account_number = str(
            authorization.get("receiver_bank_account_number")
            or metadata.get("receiver_bank_account_number")
            or data.get("account_number")
            or ""
        ).strip()
        currency = str(data.get("currency") or "NGN").strip().upper() or "NGN"
        paid_at = _parse_iso_datetime(data.get("paid_at") or data.get("created_at"))

        is_confirmed_pay_in = (
            event_type == "charge.success"
            and status == "success"
            and channel in _PAY_IN_CHANNELS
            and bool(account_number)
        )

        raw_amount = data.get("amount")
        amount_kobo = 0
        if is_confirmed_pay_in:
            if isinstance(raw_amount, bool) or not isinstance(raw_amount, int) or raw_amount <= 0:
                raise PaymentProviderError(
                    code="INVALID_WEBHOOK_PAYLOAD",
                    message="Pay-in webhook amount must be a positive integer in kobo.",
                    status_code=400,
                )
            if not provider_reference:
                raise PaymentProviderError(
                    code="INVALID_WEBHOOK_PAYLOAD",
                    message="Pay-in webhook is missing provider reference.",
                    status_code=400,
                )
            amount_kobo = raw_amount
        elif isinstance(raw_amount, int) and not isinstance(raw_amount, bool) and raw_amount > 0:
            amount_kobo = raw_amount

        safe_meta = {
            "channel": channel,
            "status": status,
            "gateway_response": str(data.get("gateway_response") or ""),
        }
        return PayInWebhookEvent(
            provider=self.provider_name,
            event_key=event_key,
            event_type=event_type or "unknown",
            provider_reference=provider_reference,
            account_number=account_number,
            amount_kobo=amount_kobo,
            currency=currency,
            paid_at=paid_at,
            is_confirmed_pay_in=is_confirmed_pay_in,
            raw_metadata=safe_meta,
        )

    def simulate_pay_in(
        self,
        *,
        account_number: str,
        amount_kobo: int,
        currency: str = "NGN",
        reference: str | None = None,
    ) -> SimulatedPayInEvent:
        """Build a signed Paystack charge.success webhook payload for sandbox testing."""
        if self._app_env == "production":
            raise PaymentProviderError(
                code="SIMULATION_FORBIDDEN",
                message="Pay-in simulation is disabled in production.",
                status_code=403,
            )
        if isinstance(amount_kobo, bool) or not isinstance(amount_kobo, int) or amount_kobo <= 0:
            raise PaymentProviderError(
                code="INVALID_AMOUNT",
                message="Simulated pay-in amount must be a positive integer in kobo.",
                status_code=400,
            )
        clean_account = account_number.strip()
        if not clean_account:
            raise PaymentProviderError(
                code="INVALID_ACCOUNT_NUMBER",
                message="Simulated pay-in account_number must not be empty.",
                status_code=400,
            )
        secret = self._signing_secret()
        if not secret:
            raise PaymentProviderError(
                code="PAYMENT_PROVIDER_NOT_CONFIGURED",
                message="Paystack webhook signing secret is not configured.",
                status_code=503,
            )

        ref = reference or f"sim_{uuid.uuid4().hex[:16]}"
        event_id = f"evt_sim_{uuid.uuid4().hex[:16]}"
        paid_at_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        payload: dict[str, Any] = {
            "id": event_id,
            "event": "charge.success",
            "data": {
                "id": event_id,
                "status": "success",
                "reference": ref,
                "amount": amount_kobo,
                "currency": currency.strip().upper() or "NGN",
                "channel": "dedicated_nuban",
                "paid_at": paid_at_iso,
                "gateway_response": "Approved (sandbox simulation)",
                "authorization": {
                    "channel": "dedicated_nuban",
                    "receiver_bank_account_number": clean_account,
                },
            },
        }
        raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        signature = hmac.new(
            secret.encode("utf-8"),
            raw_body,
            hashlib.sha512,
        ).hexdigest()
        return SimulatedPayInEvent(
            provider=self.provider_name,
            headers={
                "X-Paystack-Signature": signature,
                "Content-Type": "application/json",
            },
            raw_body=raw_body,
            payload=payload,
            signature=signature,
        )
