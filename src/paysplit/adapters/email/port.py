"""Vendor-agnostic EmailProvider port (INV-13, AD-1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """Outbound transactional email message."""

    to: str
    subject: str
    html: str
    text: str
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class EmailSendResult:
    """Result returned by an EmailProvider adapter."""

    provider: str
    provider_message_id: str


class EmailDeliveryError(Exception):
    """Raised when an EmailProvider fails to deliver a message."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@runtime_checkable
class EmailProvider(Protocol):
    """Port for sending transactional emails."""

    def send(self, message: EmailMessage) -> EmailSendResult:
        """Send an email and return provider metadata, raising EmailDeliveryError on failure."""
        ...
