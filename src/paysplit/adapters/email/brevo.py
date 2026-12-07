"""Brevo implementation of EmailProvider using Brevo Transactional Email API (INV-13)."""

from __future__ import annotations

from email.utils import parseaddr
from typing import Any

import httpx

from paysplit.adapters.email.port import (
    EmailDeliveryError,
    EmailMessage,
    EmailProvider,
    EmailSendResult,
)

BREVO_SEND_URL = "https://api.brevo.com/v3/smtp/email"


class BrevoEmailProvider(EmailProvider):
    """Transactional email adapter backed by Brevo REST API v3."""

    provider_name = "brevo"

    def __init__(
        self,
        *,
        api_key: str,
        default_from: str,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not api_key:
            raise ValueError("BREVO_API_KEY must be configured")
        if not default_from:
            raise ValueError("EMAIL_FROM must be configured")
        sender_name, sender_email = parseaddr(default_from)
        if not sender_email:
            raise ValueError("EMAIL_FROM must contain a valid email address")
        self._api_key = api_key
        self._sender_name = sender_name or "PaySplit"
        self._sender_email = sender_email
        self._timeout_seconds = timeout_seconds

    def send(self, message: EmailMessage) -> EmailSendResult:
        """Send an email via Brevo's /v3/smtp/email endpoint."""
        payload: dict[str, Any] = {
            "sender": {"name": self._sender_name, "email": self._sender_email},
            "to": [{"email": message.to}],
            "subject": message.subject,
            "htmlContent": message.html,
            "textContent": message.text,
        }
        headers = {
            "api-key": self._api_key,
            "accept": "application/json",
            "content-type": "application/json",
        }

        try:
            response = httpx.post(
                BREVO_SEND_URL,
                json=payload,
                headers=headers,
                timeout=self._timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise EmailDeliveryError(f"Brevo request failed: {exc}", retryable=True) from exc

        if response.status_code >= 400:
            retryable = response.status_code == 429 or response.status_code >= 500
            raise EmailDeliveryError(
                f"Brevo API error {response.status_code}: {response.text[:300]}",
                retryable=retryable,
            )

        data = response.json()
        message_id = str(data.get("messageId", "")) if isinstance(data, dict) else ""
        if not message_id:
            raise EmailDeliveryError("Brevo returned an empty messageId", retryable=True)

        return EmailSendResult(provider=self.provider_name, provider_message_id=message_id)
