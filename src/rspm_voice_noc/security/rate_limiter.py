"""Bounded sliding-window rate limiter to protect API & MFA endpoints from traffic bursts."""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimitDecision:
    """Outcome of checking a rate-limit bucket for one client key."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    bucket: str


class SlidingWindowRateLimiter:
    """Thread-safe per-key sliding-window limiter with bounded LRU bucket eviction."""

    def __init__(self, max_clients: int = 2048, window_seconds: float = 60.0) -> None:
        self._max_clients = max(16, max_clients)
        self._window_seconds = max(1.0, window_seconds)
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def check(self, client_key: str, bucket: str, limit: int) -> RateLimitDecision:
        """Record a hit if allowed under `limit` per window; reject with retry-after when full."""
        now = time.monotonic()
        cutoff = now - self._window_seconds
        composite_key = f"{bucket}:{client_key}"

        with self._lock:
            dq = self._buckets.get(composite_key)
            if dq is None:
                dq = deque()
                self._buckets[composite_key] = dq
            else:
                self._buckets.move_to_end(composite_key)

            while dq and dq[0] <= cutoff:
                dq.popleft()

            while len(self._buckets) > self._max_clients:
                self._buckets.popitem(last=False)

            if len(dq) >= limit:
                oldest = dq[0] if dq else now
                retry_after = max(1, math.ceil((oldest + self._window_seconds) - now))
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    bucket=bucket,
                )

            dq.append(now)
            remaining = max(0, limit - len(dq))
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=remaining,
                retry_after_seconds=0,
                bucket=bucket,
            )
