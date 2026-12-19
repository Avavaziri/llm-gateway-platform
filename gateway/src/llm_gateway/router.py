"""Tries a route's targets in order, with retries, failover and back-pressure.

For each target, in order:
  skip it if drained, its circuit is open, it is cooling down after a 429, or it is full;
  call it; on a 5xx retry it (jittered backoff, within the retry budget and the request
  deadline); on a timeout, 429, 401, 402, 403, 404 or billing error move straight to the
  next target; on a 400 give up, because every provider would refuse the same request.
While later targets remain, one attempt may use at most half of the time left, so a hung
provider cannot use up the whole deadline before the fallback is tried.
If every target fails, the caller gets 429 or 503 with a Retry-After, so it backs off too.
"""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field

from opentelemetry import trace

from . import telemetry
from .config import GatewayConfig, ProviderConfig, Route
from .metrics import BREAKER_STATE_VALUE, Metrics
from .providers import (
    BadRequest,
    Completion,
    Misconfigured,
    Provider,
    ProviderError,
    RateLimited,
    TimedOut,
)
from .resilience import CircuitBreaker, Clock, Cooldown, Limiter, RetryBudget


@dataclass
class Attempt:
    provider: str
    model: str
    result: str
    status: int | None = None


@dataclass
class RouteResult:
    completion: Completion
    provider: str
    route: str
    fallback: bool
    attempts: list[Attempt] = field(default_factory=list)


class NoTargetAvailable(Exception):
    """Every target was skipped or failed. `status` is 429 or 503 for the client."""

    def __init__(
        self,
        route: str,
        attempts: list[Attempt],
        skips: list[tuple[str, str]],
        status: int,
        retry_after: float,
    ):
        super().__init__(f"route {route!r}: no provider could serve the request")
        self.route = route
        self.attempts = attempts
        self.skips = skips
        self.status = status
        self.retry_after = retry_after


class ProviderState:
    def __init__(
        self, provider: Provider, config: ProviderConfig, breaker: CircuitBreaker, clock: Clock
    ):
        self.provider = provider
        self.config = config
        self.breaker = breaker
        self.cooldown = Cooldown(clock)
        self.limiter = Limiter(config.max_concurrency)


class Router:
    def __init__(
        self,
        config: GatewayConfig,
        providers: dict[str, Provider],
        metrics: Metrics,
        *,
        clock: Clock = time.monotonic,
        sleep=asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.config = config
        self.metrics = metrics
        self.clock = clock
        self.sleep = sleep
        self.rng = rng or random.Random()  # noqa: S311 - jitter, not security
        res = config.resilience
        self.budget = RetryBudget(res.retry_budget_ratio, res.retry_budget_burst)
        self.states = {
            name: ProviderState(
                providers[name],
                pc,
                CircuitBreaker(res.breaker_failure_threshold, res.breaker_open_seconds, clock),
                clock,
            )
            for name, pc in config.providers.items()
        }
        for name, pc in config.providers.items():
            metrics.drained.labels(name).set(1 if pc.drained else 0)
            metrics.breaker_state.labels(name).set(0)

    def has_usable_target(self) -> bool:
        return any(
            not self.config.providers[t.provider].drained
            for route in self.config.routes.values()
            for t in route.targets
        )

    def _backoff(self, attempt: int) -> float:
        res = self.config.resilience
        cap = min(res.retry_max_delay_seconds, res.retry_base_delay_seconds * 2 ** (attempt - 1))
        return self.rng.uniform(0, cap)

    def _publish_breaker(self, name: str) -> None:
        state = self.states[name].breaker.state
        self.metrics.breaker_state.labels(name).set(BREAKER_STATE_VALUE[state])

    async def complete(
        self,
        route: Route,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
        temperature: float | None,
    ) -> RouteResult:
        res = self.config.resilience
        deadline = self.clock() + res.request_deadline_seconds
        self.budget.on_request()
        attempts: list[Attempt] = []
        skips: list[tuple[str, str]] = []
        span = trace.get_current_span()

        def failed(target, exc: ProviderError) -> None:
            attempts.append(Attempt(target.provider, target.model, exc.kind, exc.status))
            self.metrics.attempts.labels(target.provider, target.model, exc.kind).inc()

        def skip(provider: str, reason: str) -> None:
            skips.append((provider, reason))
            self.metrics.skips.labels(provider, reason).inc()
            span.add_event("provider.skipped", {"provider": provider, "reason": reason})

        for index, target in enumerate(route.targets):
            state = self.states[target.provider]
            if state.config.drained:
                skip(target.provider, "drained")
                continue
            if state.cooldown.active():
                skip(target.provider, "cooldown")
                continue
            if not state.breaker.allow():
                self._publish_breaker(target.provider)
                skip(target.provider, "circuit_open")
                continue

            try:
                for attempt_no in range(route.attempts_per_target):
                    if attempt_no > 0:
                        if not self.budget.try_spend():
                            skip(target.provider, "retry_budget")
                            break
                        delay = self._backoff(attempt_no)
                        if self.clock() + delay >= deadline:
                            break
                        span.add_event(
                            "retry.backoff",
                            {"provider": target.provider, "delay_seconds": round(delay, 3)},
                        )
                        await self.sleep(delay)
                    remaining = deadline - self.clock()
                    if remaining <= 0:
                        break
                    if not state.limiter.try_acquire():
                        skip(target.provider, "saturated")
                        break
                    self.metrics.in_flight.labels(target.provider).inc()
                    started = self.clock()
                    try:
                        with telemetry.provider_span(
                            target.provider,
                            target.model,
                            max_tokens,
                            temperature,
                            attempt_no + 1,
                            messages,
                        ) as pspan:
                            completion = await state.provider.complete(
                                target.model,
                                messages,
                                max_tokens,
                                temperature,
                                timeout=self._attempt_timeout(
                                    state, remaining, len(route.targets) - index - 1
                                ),
                            )
                            telemetry.record_completion(pspan, completion)
                    except RateLimited as exc:
                        cooldown = min(
                            exc.retry_after
                            if exc.retry_after is not None
                            else res.default_rate_limit_cooldown_seconds,
                            res.max_rate_limit_cooldown_seconds,
                        )
                        state.cooldown.start(cooldown)
                        state.breaker.release_probe()
                        failed(target, exc)
                        break
                    except BadRequest as exc:
                        state.breaker.release_probe()
                        failed(target, exc)
                        raise
                    except Misconfigured as exc:
                        state.breaker.record_failure()
                        failed(target, exc)
                        break
                    except TimedOut as exc:
                        state.breaker.record_failure()
                        failed(target, exc)
                        break
                    except ProviderError as exc:
                        state.breaker.record_failure()
                        failed(target, exc)
                        if state.breaker.state != "closed":
                            break
                        continue
                    else:
                        state.breaker.record_success()
                        attempts.append(Attempt(target.provider, target.model, "ok", 200))
                        m = self.metrics
                        m.attempts.labels(target.provider, target.model, "ok").inc()
                        elapsed = self.clock() - started
                        m.latency.labels(target.provider, target.model).observe(elapsed)
                        for direction, count in (
                            ("input", completion.input_tokens),
                            ("output", completion.output_tokens),
                        ):
                            if count:
                                m.tokens.labels(target.provider, target.model, direction).inc(count)
                        if index > 0:
                            m.fallbacks.labels(route.name, target.provider).inc()
                        return RouteResult(
                            completion, target.provider, route.name, index > 0, attempts
                        )
                    finally:
                        state.limiter.release()
                        self.metrics.in_flight.labels(target.provider).dec()
                        self._publish_breaker(target.provider)
            finally:
                # A half-open probe that ended without a verdict must not block later ones.
                state.breaker.release_probe()

        raise self._exhausted(route, attempts, skips)

    @staticmethod
    def _attempt_timeout(state: ProviderState, remaining: float, targets_after: int) -> float:
        share = remaining / 2 if targets_after else remaining
        return min(state.config.timeout_seconds, share)

    def _exhausted(
        self, route: Route, attempts: list[Attempt], skips: list[tuple[str, str]]
    ) -> NoTargetAvailable:
        reasons = {a.result for a in attempts} | {r for _, r in skips}
        rate_limited = bool(reasons) and reasons <= {
            "rate_limited",
            "cooldown",
            "saturated",
            "retry_budget",
        }
        waits = [
            self.states[t.provider].cooldown.remaining()
            for t in route.targets
            if self.states[t.provider].cooldown.active()
        ]
        retry_after = max(1.0, min(waits)) if waits else 1.0
        if not rate_limited:
            retry_after = max(retry_after, min(5.0, self.config.resilience.breaker_open_seconds))
        return NoTargetAvailable(
            route.name, attempts, skips, 429 if rate_limited else 503, retry_after
        )
