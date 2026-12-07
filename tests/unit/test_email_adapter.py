"""Unit tests for EmailProvider Resend adapter (INV-13)."""

from __future__ import annotations

from typing import Any

import pytest
import resend

from paysplit.adapters.email.port import EmailDeliveryError, EmailMessage
from paysplit.adapters.email.resend import ResendEmailProvider


def test_resend_provider_validates_config() -> None:
    with pytest.raises(ValueError):
        ResendEmailProvider(api_key="", default_from="PaySplit <no-reply@example.com>")
    with pytest.raises(ValueError):
        ResendEmailProvider(api_key="re_test_123", default_from="")


def test_resend_provider_send_success(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_send(params: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, str]:
        captured["params"] = params
        captured["options"] = options
        return {"id": "msg_123"}

    monkeypatch.setattr(resend.Emails, "send", _fake_send)
    provider = ResendEmailProvider(
        api_key="re_test_123",
        default_from="PaySplit <onboarding@resend.dev>",
    )
    result = provider.send(
        EmailMessage(
            to="user@example.com",
            subject="Verify",
            html="<p>Hi</p>",
            text="Hi",
            idempotency_key="verify-1",
        )
    )
    assert result.provider == "resend"
    assert result.provider_message_id == "msg_123"
    assert captured["params"]["to"] == ["user@example.com"]
    assert captured["options"] == {"idempotency_key": "verify-1"}


def test_resend_provider_maps_sdk_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("network timeout")

    monkeypatch.setattr(resend.Emails, "send", _boom)
    provider = ResendEmailProvider(
        api_key="re_test_123",
        default_from="PaySplit <onboarding@resend.dev>",
    )
    with pytest.raises(EmailDeliveryError):
        provider.send(
            EmailMessage(to="user@example.com", subject="Verify", html="<p>Hi</p>", text="Hi")
        )
