"""Thread-safe bounded sliding-window rate limiter and trusted-proxy IP extraction."""

import ipaddress
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from threading import Lock

from app.infrastructure.config import Settings


class SlidingWindowRateLimiter:
    """Bounded per-key sliding-window rate limiter with expired-key cleanup and LRU cap."""

    def __init__(
        self,
        *,
        time_fn: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be at least 1")
        self._time_fn = time_fn
        self._max_keys = max_keys
        self._events: OrderedDict[str, tuple[deque[float], int]] = OrderedDict()
        self._lock = Lock()

    @property
    def active_key_count(self) -> int:
        """Return number of tracked keys currently resident in memory."""
        with self._lock:
            return len(self._events)

    def check_and_record(
        self,
        *,
        key: str,
        max_attempts: int,
        window_seconds: int,
        max_keys: int | None = None,
    ) -> bool:
        """Record an attempt for `key`; return True if allowed or False if rate-limited."""
        return self.check_and_record_many(
            [(key, max_attempts, window_seconds)],
            max_keys=max_keys,
        )

    def check_and_record_many(
        self,
        checks: list[tuple[str, int, int]],
        *,
        max_keys: int | None = None,
    ) -> bool:
        """Atomically verify and record multiple independent sliding-window buckets."""
        now = self._time_fn()
        capacity = max_keys if max_keys is not None and max_keys >= 1 else self._max_keys
        with self._lock:
            self._prune_expired_locked(now)
            buckets: list[tuple[str, deque[float], int]] = []
            for key, max_attempts, window_seconds in checks:
                cutoff = now - float(window_seconds)
                entry = self._events.get(key)
                if entry is None:
                    bucket: deque[float] = deque()
                else:
                    bucket, _ = entry
                    while bucket and bucket[0] <= cutoff:
                        bucket.popleft()
                    if not bucket:
                        self._events.pop(key, None)
                if len(bucket) >= max_attempts:
                    return False
                buckets.append((key, bucket, window_seconds))

            for key, bucket, window_seconds in buckets:
                if key not in self._events:
                    while len(self._events) >= capacity:
                        self._events.popitem(last=False)
                bucket.append(now)
                self._events[key] = (bucket, window_seconds)
                self._events.move_to_end(key)
            return True

    def prune_expired(self) -> int:
        """Remove all expired keys and return the number of keys evicted."""
        now = self._time_fn()
        with self._lock:
            return self._prune_expired_locked(now)

    def _prune_expired_locked(self, now: float) -> int:
        expired_keys: list[str] = []
        for key, (bucket, window_seconds) in self._events.items():
            cutoff = now - float(window_seconds)
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                expired_keys.append(key)
        for key in expired_keys:
            del self._events[key]
        return len(expired_keys)

    def reset(self) -> None:
        """Clear all recorded rate-limit windows (for tests)."""
        with self._lock:
            self._events.clear()


def _is_trusted_ip(
    candidate: str,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if not networks:
        return False
    try:
        addr = ipaddress.ip_address(candidate.strip())
    except ValueError:
        return False
    return any(addr in net for net in networks)


def extract_client_ip(
    *,
    remote_host: str | None,
    x_forwarded_for: str | None,
    settings: Settings,
) -> str:
    """Extract client IP without trusting arbitrary X-Forwarded-For unless peer is trusted."""
    peer = (remote_host or "unknown").strip() or "unknown"
    trusted = settings.trusted_proxy_networks
    if not trusted or not x_forwarded_for or not _is_trusted_ip(peer, trusted):
        return peer

    forwarded_chain = [part.strip() for part in x_forwarded_for.split(",") if part.strip()]
    for hop in reversed(forwarded_chain):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not _is_trusted_ip(hop, trusted):
            return hop
    return peer


_login_rate_limiter = SlidingWindowRateLimiter()


def get_login_rate_limiter() -> SlidingWindowRateLimiter:
    """Return the shared login rate limiter instance."""
    return _login_rate_limiter
