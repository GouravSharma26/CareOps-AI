"""Thread-safe in-memory sliding-window rate limiter for authentication endpoints."""

import time
from collections import deque
from collections.abc import Callable
from threading import Lock


class SlidingWindowRateLimiter:
    """Bounded per-key sliding-window rate limiter."""

    def __init__(self, *, time_fn: Callable[[], float] = time.monotonic) -> None:
        self._time_fn = time_fn
        self._events: dict[str, deque[float]] = {}
        self._lock = Lock()

    def check_and_record(self, *, key: str, max_attempts: int, window_seconds: int) -> bool:
        """Record an attempt for `key`; return True if allowed or False if rate-limited."""
        now = self._time_fn()
        cutoff = now - float(window_seconds)
        with self._lock:
            bucket = self._events.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_attempts:
                return False
            bucket.append(now)
            return True

    def reset(self) -> None:
        """Clear all recorded rate-limit windows (for tests)."""
        with self._lock:
            self._events.clear()


_login_rate_limiter = SlidingWindowRateLimiter()


def get_login_rate_limiter() -> SlidingWindowRateLimiter:
    """Return the shared login rate limiter instance."""
    return _login_rate_limiter
