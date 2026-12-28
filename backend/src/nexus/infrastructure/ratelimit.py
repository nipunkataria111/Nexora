"""In-process token-bucket rate limiter (per key). Bounded memory; injectable clock for tests.

Scope: PER PROCESS. With N API replicas a caller can get up to N x the limit; a shared (Redis/Postgres) limiter is a deployment
decision, recorded in the decision register. This is a guard against runaway clients and cheap abuse, not a billing meter.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class _Bucket:
    tokens: float
    at: float


class RateLimiter:
    def __init__(
        self, per_minute: int, burst: int, *, clock: Callable[[], float] = time.monotonic, max_keys: int = 50_000
    ) -> None:
        self.enabled = per_minute > 0
        self._rate = per_minute / 60.0
        self._cap = float(max(burst, 1))
        self._clock, self._max_keys = clock, max_keys
        self._b: dict[str, _Bucket] = {}

    def check(self, key: str) -> int:
        """0 = allowed (one token spent). >0 = refused; the value is the seconds to wait (Retry-After)."""
        if not self.enabled:
            return 0
        now = self._clock()
        b = self._b.get(key)
        if b is None:
            if len(self._b) >= self._max_keys:
                self._sweep(now)
            b = self._b[key] = _Bucket(self._cap, now)
        b.tokens = min(self._cap, b.tokens + (now - b.at) * self._rate)
        b.at = now
        if b.tokens >= 1.0:
            b.tokens -= 1.0
            return 0
        return max(1, int((1.0 - b.tokens) / self._rate) + 1)

    def _sweep(self, now: float) -> None:
        """Drop buckets that have fully refilled (they carry no information); if that frees nothing, drop the oldest half."""
        full = [k for k, b in self._b.items() if b.tokens + (now - b.at) * self._rate >= self._cap]
        for k in full:
            del self._b[k]
        if len(self._b) >= self._max_keys:
            for k, _ in sorted(self._b.items(), key=lambda kv: kv[1].at)[: self._max_keys // 2]:
                del self._b[k]
