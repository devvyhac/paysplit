"""Resend implementation of EmailProvider (INV-13)."""

from __future__ import annotations

from typing import Any

import resend

from paysplit.adapters.email.port import (
    EmailDeliveryError,
    EmailMessage,
    EmailProvider,
    EmailSendResult,
)


class ResendEmailProvider(EmailProvider):
    """Transactional email adapter backed by Resend."""

    def __init__(self, *, api_key: str, default_from: str) -> None:
        if not api_key:
            raise ValueError("RESEND_API_KEY must be configured")
        if not default_from:
            raise ValueError("EMAIL_FROM must be configured")
        self._api_key = api_key
        self._default_from = default_from

    def send(self, message: EmailMessage) -> EmailSendResult:
        """Send an email via Resend SDK."""
        resend.api_key = self._api_key
        params: resend.Emails.SendParams = {
            "from": self._default_from,
            "to": [message.to],
            "subject": message.subject,
            "html": message.html,
            "text": message.text,
        }
        options: dict[str, Any] = {}
        if message.idempotency_key:
            options["idempotency_key"] = message.idempotency_key

        try:
            if options:
                response = resend.Emails.send(params, options=options)  # type: ignore[arg-type]
            else:
                response = resend.Emails.send(params)
        except Exception as exc:
            raise EmailDeliveryError(f"Resend send failed: {exc}", retryable=True) from exc

        message_id = ""
        if isinstance(response, dict):
            message_id = str(response.get("id", ""))
        elif hasattr(response, "id"):
            message_id = str(getattr(response, "id", ""))

        if not message_id:
            raise EmailDeliveryError("Resend returned an empty message id", retryable=True)

        return EmailSendResult(provider="resend", provider_message_id=message_id)
