"""Protection against many users at once: rate limits, a cap on live streams, a tiny TTL cache.

Everything here is in-process and thread-safe. The API runs as one process on purpose (the
investigation queue, the stream cap and these counters are per process), so scale it with
threads and a bigger machine, not with `--workers`.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable


class RateLimiter:
    """Sliding-window limiter: at most `limit` hits per key in any `window` seconds."""

    def __init__(
        self, limit: int, window: float = 60.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit, self.window, self._clock = limit, window, clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._last_sweep = clock()

    def hit(self, key: str) -> float:
        """Record a hit. Returns 0.0 if allowed, else the seconds to wait before retrying."""
        now = self._clock()
        with self._lock:
            self._sweep(now)
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                return max(0.1, q[0] + self.window - now)
            q.append(now)
            return 0.0

    def _sweep(self, now: float) -> None:
        """Forget keys that have been quiet for a window, so memory cannot grow without bound."""
        if now - self._last_sweep < self.window:
            return
        self._last_sweep = now
        for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - self.window]:
            del self._hits[k]


class Slots:
    """A bounded number of concurrent things (live streams). `take()` never blocks."""

    def __init__(self, size: int) -> None:
        self.size = size
        self._free = size
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self._free <= 0:
                return False
            self._free -= 1
            return True

    def give(self) -> None:
        with self._lock:
            self._free = min(self.size, self._free + 1)

    @property
    def in_use(self) -> int:
        with self._lock:
            return self.size - self._free


class TTLCache[T]:
    """Remember one computed value for `ttl` seconds (a burst of readers shares one query)."""

    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl, self._clock = ttl, clock
        self._value: T | None = None
        self._at = float("-inf")
        self._lock = threading.Lock()

    def get(self, compute: Callable[[], T]) -> T:
        with self._lock:
            now = self._clock()
            if self._value is None or now - self._at > self.ttl:
                self._value, self._at = compute(), now
            return self._value

    def clear(self) -> None:
        with self._lock:
            self._value, self._at = None, float("-inf")
