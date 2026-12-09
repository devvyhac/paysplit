"""Structured JSON logging with request_id context and PII/secret scrubbing (INV-14)."""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

_request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "bvn",
    "nin",
    "identifier",
    "account_number",
    "email",
    "jwt",
    "selfie",
)

_JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_BEARER_PATTERN = re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]+")
_RESEND_KEY_PATTERN = re.compile(r"\bre_[A-Za-z0-9_]{8,}\b")
_FLUTTERWAVE_KEY_PATTERN = re.compile(r"\bFLWSECK(?:_TEST)?-[A-Za-z0-9-]+")
_BREVO_KEY_PATTERN = re.compile(r"\bxkeysib-[A-Za-z0-9-]{8,}\b")
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_TOKEN_PARAM_PATTERN = re.compile(
    r"([?&](?:token|access_token|refresh_token)=)[^&\s'\"]+",
    re.IGNORECASE,
)
_KYC_KV_PATTERN = re.compile(
    r'(?i)("?(?:bvn|nin|identifier|account_number)"?\s*[:=]\s*"?)([A-Za-z0-9]{6,20})("?)'
)
_ELEVEN_DIGIT_PATTERN = re.compile(r"\b\d{11}\b")


def set_request_id(request_id: str | None) -> None:
    """Bind the current request_id to the logging context."""
    _request_id_var.set(request_id)


def get_request_id() -> str | None:
    """Return the current request_id from the logging context."""
    return _request_id_var.get()


def scrub_string(value: str) -> str:
    """Scrub token-like patterns, KYC identifiers, and emails from arbitrary log strings."""
    cleaned = _BEARER_PATTERN.sub(f"Bearer {REDACTED}", value)
    cleaned = _JWT_PATTERN.sub(REDACTED, cleaned)
    cleaned = _RESEND_KEY_PATTERN.sub(REDACTED, cleaned)
    cleaned = _BREVO_KEY_PATTERN.sub(REDACTED, cleaned)
    cleaned = _FLUTTERWAVE_KEY_PATTERN.sub(REDACTED, cleaned)
    cleaned = _TOKEN_PARAM_PATTERN.sub(rf"\1{REDACTED}", cleaned)
    cleaned = _KYC_KV_PATTERN.sub(rf"\1{REDACTED}\3", cleaned)
    cleaned = _ELEVEN_DIGIT_PATTERN.sub(REDACTED, cleaned)
    cleaned = _EMAIL_PATTERN.sub(REDACTED, cleaned)
    return cleaned


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered == "identifier_last4":
        return False
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


def scrub_value(value: Any, *, key: str | None = None) -> Any:
    """Recursively redact sensitive keys and token patterns."""
    if key is not None and _is_sensitive_key(key):
        return REDACTED
    if isinstance(value, dict):
        return {str(k): scrub_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_value(item) for item in value]
    if isinstance(value, str):
        return scrub_string(value)
    return value


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with PII scrubbing."""

    _RESERVED_ATTRS = frozenset(
        {
            "args",
            "asctime",
            "created",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "module",
            "msecs",
            "message",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "taskName",
        }
    )

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub_string(record.getMessage()),
            "request_id": get_request_id(),
        }
        extras = {
            k: scrub_value(v, key=k)
            for k, v in record.__dict__.items()
            if k not in self._RESERVED_ATTRS and not k.startswith("_")
        }
        if extras:
            payload["extra"] = extras
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with structured JSON output."""
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]


def get_logger(name: str) -> logging.Logger:
    """Return a named logger."""
    return logging.getLogger(name)
