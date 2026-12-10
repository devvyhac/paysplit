"""Headers sent with every API response (E12-S4)."""

from __future__ import annotations

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    # Browsers ignore this over plain HTTP, so local development is unaffected.
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}
