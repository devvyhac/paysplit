"""Optional Sentry error tracking. Off unless SENTRY_DSN is set (E12-S6, INV-14)."""

from __future__ import annotations

from typing import Any

import sentry_sdk

from paysplit.common.config import Settings
from paysplit.common.logging import REDACTED


def scrub_event(event: Any, _hint: Any = None) -> Any:
    """Drop everything in an event that can carry customer data.

    Exception messages (SQL parameters, provider replies), request data and log arguments are
    removed rather than pattern-matched: names and account numbers match no pattern. What is
    left is the error type, the code location and the log message template.
    """
    for key in ("user", "extra", "breadcrumbs"):
        event.pop(key, None)
    request = event.get("request")
    if request:
        # Path only: query strings carry reset tokens and search text.
        event["request"] = {
            "method": request.get("method"),
            "url": str(request.get("url", "")).split("?", 1)[0],
        }
    for exception in (event.get("exception") or {}).get("values") or []:
        exception["value"] = REDACTED
    logentry = event.get("logentry")
    if logentry:
        event["logentry"] = {"message": logentry.get("message")}
    event.pop("message", None)
    return event


def configure_sentry(settings: Settings, **options: Any) -> None:
    """Start Sentry when a DSN is configured; otherwise do nothing."""
    if not settings.SENTRY_DSN.strip():
        return
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN.strip(),
        environment=settings.APP_ENV,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        max_breadcrumbs=0,
        before_send=scrub_event,
        **options,
    )
