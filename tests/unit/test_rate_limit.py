"""Unit tests for the in-memory sliding-window rate limiter (AD-7)."""

from __future__ import annotations

from paysplit.common.rate_limit import InMemoryRateLimiter


def test_rate_limiter_blocks_after_max_requests() -> None:
    limiter = InMemoryRateLimiter()
    for _ in range(3):
        result = limiter.check("login:127.0.0.1", max_requests=3, window_seconds=60)
        assert result.allowed is True

    blocked = limiter.check("login:127.0.0.1", max_requests=3, window_seconds=60)
    assert blocked.allowed is False
    assert blocked.retry_after >= 1
    assert blocked.remaining == 0

    other_ip = limiter.check("login:10.0.0.2", max_requests=3, window_seconds=60)
    assert other_ip.allowed is True
