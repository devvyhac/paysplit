"""Unit tests for structured JSON logging and PII/secret scrubbing (INV-14)."""

from __future__ import annotations

import json
import logging

from paysplit.common.logging import REDACTED, JsonFormatter, set_request_id


def test_json_formatter_scrubs_secrets_and_pii() -> None:
    formatter = JsonFormatter()
    set_request_id("11111111-1111-1111-1111-111111111111")
    try:
        record = logging.LogRecord(
            name="paysplit.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=10,
            msg=(
                "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig "
                "re_abcdef123456 alice@example.com "
                "https://app.paysplit.ng/verify?token=secret_verify_tok_123&next=/home"
            ),
            args=(),
            exc_info=None,
        )
        record.password = "SuperSecret123"
        record.refresh_token = "raw-refresh-token"
        record.email = "alice@example.com"
        record.safe_count = 42

        rendered = formatter.format(record)
    finally:
        set_request_id(None)

    assert "SuperSecret123" not in rendered
    assert "raw-refresh-token" not in rendered
    assert "alice@example.com" not in rendered
    assert "eyJhbGciOiJIUzI1NiJ9" not in rendered
    assert "re_abcdef123456" not in rendered
    assert "secret_verify_tok_123" not in rendered
    assert f"?token={REDACTED}&next=/home" in rendered

    parsed = json.loads(rendered)
    assert parsed["request_id"] == "11111111-1111-1111-1111-111111111111"
    assert parsed["extra"]["password"] == REDACTED
    assert parsed["extra"]["refresh_token"] == REDACTED
    assert parsed["extra"]["email"] == REDACTED
    assert parsed["extra"]["safe_count"] == 42
