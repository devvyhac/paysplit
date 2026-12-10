"""In-memory per-instance sliding-window rate limiter (AD-7)."""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request

from paysplit.common.config import Settings
from paysplit.common.errors import RateLimitExceededError


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    """Outcome of a rate-limit check."""

    allowed: bool
    retry_after: int
    remaining: int


class InMemoryRateLimiter:
    """Thread-safe sliding-window rate limiter (per-instance, AD-7)."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._windows: dict[str, int] = {}
        self._lock = threading.Lock()

    def check(self, key: str, *, max_requests: int, window_seconds: int) -> RateLimitResult:
        """Record a request if under limit, or return retry_after seconds."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            # Each bucket expires by its own window: scopes have different ones.
            stale_keys = [
                k for k, q in self._buckets.items() if not q or q[-1] <= now - self._windows[k]
            ]
            for stale_key in stale_keys:
                del self._buckets[stale_key]
                del self._windows[stale_key]

            self._windows[key] = window_seconds
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                oldest = bucket[0]
                retry_after = max(1, math.ceil(oldest + window_seconds - now))
                return RateLimitResult(allowed=False, retry_after=retry_after, remaining=0)

            bucket.append(now)
            remaining = max(0, max_requests - len(bucket))
            return RateLimitResult(allowed=True, retry_after=0, remaining=remaining)

    def reset(self) -> None:
        """Clear all rate-limit buckets (for tests)."""
        with self._lock:
            self._buckets.clear()
            self._windows.clear()


def _client_identifier(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit(
    scope: str,
    *,
    max_attr: str,
    window_attr: str,
) -> Callable[[Request], None]:
    """Create a FastAPI dependency enforcing a configured sliding-window rate limit."""

    def _dependency(request: Request) -> None:
        enforce_rate_limit(
            request,
            f"{scope}:{_client_identifier(request)}",
            max_attr=max_attr,
            window_attr=window_attr,
        )

    return _dependency


def enforce_rate_limit(request: Request, key: str, *, max_attr: str, window_attr: str) -> None:
    """Count one request against `key` and raise 429 when the configured limit is used up."""
    limiter: InMemoryRateLimiter = request.app.state.rate_limiter
    settings: Settings = request.app.state.settings
    result = limiter.check(
        key,
        max_requests=getattr(settings, max_attr),
        window_seconds=getattr(settings, window_attr),
    )
    if not result.allowed:
        raise RateLimitExceededError(retry_after=result.retry_after)
