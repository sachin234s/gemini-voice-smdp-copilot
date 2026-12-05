"""Thread-safe bounded L1 TTL+LRU cache for high-volume read & metadata shielding."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Generic, TypeVar

V = TypeVar("V")


class BoundedTtlCache(Generic[V]):
    """In-memory L1 cache with strict maxsize LRU eviction and per-entry TTL."""

    def __init__(self, maxsize: int = 256, ttl_seconds: float = 15.0) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        self._maxsize = maxsize
        self._ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._items: OrderedDict[str, tuple[float, V]] = OrderedDict()

    def get(self, key: str) -> V | None:
        """Fetch an unexpired cached value or return None."""
        now = time.monotonic()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                self._items.pop(key, None)
                return None
            self._items.move_to_end(key)
            return value

    def set(self, key: str, value: V, ttl_seconds: float | None = None) -> None:
        """Store a value with TTL and evict least-recently-used keys past maxsize."""
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        expires_at = time.monotonic() + ttl
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
            self._items[key] = (expires_at, value)
            while len(self._items) > self._maxsize:
                self._items.popitem(last=False)

    def invalidate_all(self) -> None:
        """Clear all entries (e.g., on state-mutating writes)."""
        with self._lock:
            self._items.clear()

    def size(self) -> int:
        """Return current number of stored keys (including any unpruned entries)."""
        with self._lock:
            return len(self._items)
