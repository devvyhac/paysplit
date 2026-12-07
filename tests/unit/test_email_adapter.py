"""Unit tests for EmailProvider Brevo and Resend adapters (INV-13)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import resend

from paysplit.adapters.email.brevo import BrevoEmailProvider
from paysplit.adapters.email.port import EmailDeliveryError, EmailMessage
from paysplit.adapters.email.resend import ResendEmailProvider


def test_brevo_provider_validates_config() -> None:
    with pytest.raises(ValueError):
        BrevoEmailProvider(api_key="", default_from="PaySplit <no-reply@example.com>")
    with pytest.raises(ValueError):
        BrevoEmailProvider(api_key="xkeysib-test-123", default_from="")


def test_brevo_provider_send_success(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_post(url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return httpx.Response(201, json={"messageId": "<brevo-msg-1@brevo.com>"})

    monkeypatch.setattr(httpx, "post", _fake_post)
    provider = BrevoEmailProvider(
        api_key="xkeysib-test-123",
        default_from="PaySplit <sender@gmail.com>",
    )
    result = provider.send(
        EmailMessage(
            to="user@example.com",
            subject="Verify",
            html="<p>Hi</p>",
            text="Hi",
        )
    )
    assert result.provider == "brevo"
    assert result.provider_message_id == "<brevo-msg-1@brevo.com>"
    assert captured["json"]["sender"] == {"name": "PaySplit", "email": "sender@gmail.com"}
    assert captured["json"]["to"] == [{"email": "user@example.com"}]
    assert captured["headers"]["api-key"] == "xkeysib-test-123"


def test_brevo_provider_maps_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*_args: Any, **_kwargs: Any) -> httpx.Response:
        return httpx.Response(401, text="unauthorized")

    monkeypatch.setattr(httpx, "post", _boom)
    provider = BrevoEmailProvider(
        api_key="xkeysib-test-123",
        default_from="PaySplit <sender@gmail.com>",
    )
    with pytest.raises(EmailDeliveryError) as exc_info:
        provider.send(
            EmailMessage(to="user@example.com", subject="Verify", html="<p>Hi</p>", text="Hi")
        )
    assert exc_info.value.retryable is False


def test_resend_provider_validates_config() -> None:
    with pytest.raises(ValueError):
        ResendEmailProvider(api_key="", default_from="PaySplit <no-reply@example.com>")
    with pytest.raises(ValueError):
        ResendEmailProvider(api_key="re_test_123", default_from="")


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
