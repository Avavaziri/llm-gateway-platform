"""The pieces that stop one failing provider from taking the gateway down with it.

- CircuitBreaker: after repeated failures, stop sending traffic for a while, then probe.
- Cooldown: after a 429, leave the provider alone until its Retry-After has passed.
- Limiter: cap in-flight calls per provider; when full, fail over instead of queueing.
- RetryBudget: retries may add at most a fixed share of extra load, so a slow provider
  cannot trigger a retry storm (the "429 cascade").

All state is per process. Each pod learns about a provider on its own, which is fine:
the cost is one failed call per pod, and nothing has to be shared or kept in sync.
"""

from __future__ import annotations

import time
from collections.abc import Callable

Clock = Callable[[], float]

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class CircuitBreaker:
    def __init__(self, threshold: int, open_seconds: float, clock: Clock = time.monotonic):
        self.threshold = threshold
        self.open_seconds = open_seconds
        self.clock = clock
        self.failures = 0
        self.opened_at: float | None = None
        self.probe_in_flight = False

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return CLOSED
        if self.clock() - self.opened_at >= self.open_seconds:
            return HALF_OPEN
        return OPEN

    def allow(self) -> bool:
        state = self.state
        if state == CLOSED:
            return True
        if state == HALF_OPEN and not self.probe_in_flight:
            self.probe_in_flight = True
            return True
        return False

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None
        self.probe_in_flight = False

    def record_failure(self) -> None:
        if self.state == HALF_OPEN:
            self.opened_at = self.clock()
            self.probe_in_flight = False
            return
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = self.clock()

    def release_probe(self) -> None:
        """A half-open probe ended without a verdict (for example a 429): let another try."""
        self.probe_in_flight = False


class Cooldown:
    def __init__(self, clock: Clock = time.monotonic):
        self.clock = clock
        self.until = 0.0

    def start(self, seconds: float) -> None:
        self.until = max(self.until, self.clock() + seconds)

    def active(self) -> bool:
        return self.clock() < self.until

    def remaining(self) -> float:
        return max(0.0, self.until - self.clock())


class Limiter:
    def __init__(self, limit: int):
        self.limit = limit
        self.in_flight = 0

    def try_acquire(self) -> bool:
        if self.in_flight >= self.limit:
            return False
        self.in_flight += 1
        return True

    def release(self) -> None:
        self.in_flight = max(0, self.in_flight - 1)


class RetryBudget:
    """Token bucket: each request earns `ratio` tokens, each retry spends one."""

    def __init__(self, ratio: float, burst: float):
        self.ratio = ratio
        self.burst = burst
        self.tokens = burst

    def on_request(self) -> None:
        self.tokens = min(self.burst, self.tokens + self.ratio)

    def try_spend(self) -> bool:
        if self.tokens >= 1 - 1e-9:  # float sums like 5 x 0.2
            self.tokens -= 1
            return True
        return False
