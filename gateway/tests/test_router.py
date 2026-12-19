import random

import pytest

from llm_gateway.config import parse_config
from llm_gateway.metrics import Metrics
from llm_gateway.providers import (
    BadRequest,
    Completion,
    Misconfigured,
    RateLimited,
    TimedOut,
    Unavailable,
)
from llm_gateway.router import NoTargetAvailable, Router

MSGS = [{"role": "user", "content": "hi"}]


class Stub:
    """A provider whose next results are scripted: Completion text or an exception."""

    def __init__(self, name, script=None):
        self.name = name
        self.script = list(script or [])
        self.calls = 0

    async def complete(self, model, messages, max_tokens, temperature, timeout):
        self.calls += 1
        item = self.script.pop(0) if self.script else "ok"
        if isinstance(item, Exception):
            raise item
        return Completion(
            text=f"{self.name}:{item}",
            model=model,
            input_tokens=3,
            output_tokens=2,
            finish_reason="stop",
        )


def make(clock, a=None, b=None, *, drained_a=False, resilience=None, concurrency=8):
    cfg = parse_config(
        {
            "providers": {
                "a": {
                    "kind": "anthropic",
                    "base_url": "https://a",
                    "drained": drained_a,
                    "max_concurrency": concurrency,
                },
                "b": {"kind": "openai", "base_url": "https://b"},
            },
            "routes": {
                "r": {
                    "targets": [{"provider": "a", "model": "ma"}, {"provider": "b", "model": "mb"}],
                    "attempts_per_target": 2,
                }
            },
            "resilience": resilience
            or {"breaker_failure_threshold": 3, "breaker_open_seconds": 30},
        }
    )
    stubs = {"a": Stub("a", a), "b": Stub("b", b)}
    metrics = Metrics()
    router = Router(cfg, stubs, metrics, clock=clock, sleep=clock.sleep, rng=random.Random(1))
    return router, stubs, metrics, cfg.routes["r"]


def value(metrics, name, **labels):
    return metrics.registry.get_sample_value(name, labels) or 0


async def run(router, route):
    return await router.complete(route, MSGS, max_tokens=10, temperature=None)


@pytest.mark.anyio
async def test_primary_serves_when_healthy(clock):
    router, stubs, metrics, route = make(clock)
    result = await run(router, route)
    assert result.provider == "a" and not result.fallback
    assert stubs["b"].calls == 0
    assert (
        value(metrics, "llm_gateway_tokens_total", provider="a", model="ma", direction="input") == 3
    )


@pytest.mark.anyio
async def test_5xx_is_retried_then_fails_over(clock):
    router, stubs, metrics, route = make(clock, a=[Unavailable("x", status=503)] * 2)
    result = await run(router, route)
    assert result.provider == "b" and result.fallback
    assert stubs["a"].calls == 2 and len(clock.slept) == 1  # one backoff between tries
    assert value(metrics, "llm_gateway_fallbacks_total", route="r", provider="b") == 1
    assert [a.result for a in result.attempts] == ["unavailable", "unavailable", "ok"]


@pytest.mark.anyio
async def test_429_fails_over_at_once_and_cools_the_provider_down(clock):
    router, stubs, metrics, route = make(
        clock, a=[RateLimited("slow down", status=429, retry_after=30)]
    )
    first = await run(router, route)
    assert first.provider == "b" and stubs["a"].calls == 1 and clock.slept == []
    second = await run(router, route)
    assert second.provider == "b" and stubs["a"].calls == 1  # not called while cooling down
    assert value(metrics, "llm_gateway_provider_skips_total", provider="a", reason="cooldown") == 1
    clock.advance(30)
    third = await run(router, route)
    assert third.provider == "a" and stubs["a"].calls == 2


@pytest.mark.anyio
async def test_cooldown_is_capped(clock):
    router, _, _, route = make(
        clock,
        a=[RateLimited("x", status=429, retry_after=86400)],
        resilience={"max_rate_limit_cooldown_seconds": 60},
    )
    await run(router, route)
    clock.advance(60)
    assert (await run(router, route)).provider == "a"


@pytest.mark.anyio
async def test_breaker_opens_and_stops_calls_then_recovers_through_a_probe(clock):
    down = [Unavailable("x", status=503)] * 3
    router, stubs, metrics, route = make(clock, a=down)
    await run(router, route)  # 2 failures
    await run(router, route)  # 3rd failure opens the circuit
    calls = stubs["a"].calls
    assert calls == 3
    assert value(metrics, "llm_gateway_circuit_state", provider="a") == 1
    for _ in range(5):
        assert (await run(router, route)).provider == "b"
    assert stubs["a"].calls == calls  # no traffic while open
    clock.advance(30)
    result = await run(router, route)  # half-open probe succeeds
    assert result.provider == "a"
    assert value(metrics, "llm_gateway_circuit_state", provider="a") == 0


@pytest.mark.anyio
async def test_bad_request_is_not_failed_over(clock):
    router, stubs, _, route = make(clock, a=[BadRequest("bad", status=400)])
    with pytest.raises(BadRequest):
        await run(router, route)
    assert stubs["b"].calls == 0


@pytest.mark.anyio
async def test_misconfigured_provider_fails_over_without_retry(clock):
    router, stubs, _, route = make(clock, a=[Misconfigured("401", status=401)])
    assert (await run(router, route)).provider == "b"
    assert stubs["a"].calls == 1


@pytest.mark.anyio
async def test_drained_provider_is_skipped(clock):
    router, stubs, metrics, route = make(clock, drained_a=True)
    assert (await run(router, route)).provider == "b"
    assert stubs["a"].calls == 0
    assert value(metrics, "llm_gateway_provider_skips_total", provider="a", reason="drained") == 1


@pytest.mark.anyio
async def test_all_down_gives_503_with_retry_after(clock):
    err = [Unavailable("x", status=503)] * 2
    router, _, _, route = make(clock, a=err, b=err)
    with pytest.raises(NoTargetAvailable) as info:
        await run(router, route)
    assert info.value.status == 503 and info.value.retry_after >= 1


@pytest.mark.anyio
async def test_all_rate_limited_gives_429_with_the_shortest_wait(clock):
    router, _, _, route = make(
        clock,
        a=[RateLimited("x", status=429, retry_after=20)],
        b=[RateLimited("x", status=429, retry_after=7)],
    )
    with pytest.raises(NoTargetAvailable) as info:
        await run(router, route)
    assert info.value.status == 429 and info.value.retry_after == 7


@pytest.mark.anyio
async def test_retry_budget_stops_a_retry_storm(clock):
    flaky = [Unavailable("x", status=503), "ok"] * 50
    router, stubs, metrics, route = make(
        clock,
        a=flaky,
        resilience={
            "retry_budget_ratio": 0.1,
            "retry_budget_burst": 2,
            "breaker_failure_threshold": 1000,
        },
    )
    for _ in range(20):
        await run(router, route)
    retries = stubs["a"].calls - 20
    assert retries <= 2 + 20 * 0.1 + 1e-9  # burst plus the share earned
    assert (
        value(metrics, "llm_gateway_provider_skips_total", provider="a", reason="retry_budget") > 0
    )


@pytest.mark.anyio
async def test_saturated_provider_sheds_to_the_fallback(clock):
    router, _, metrics, route = make(clock, concurrency=1)
    router.states["a"].limiter.in_flight = 1  # pretend one call is already running
    assert (await run(router, route)).provider == "b"
    assert value(metrics, "llm_gateway_provider_skips_total", provider="a", reason="saturated") == 1


@pytest.mark.anyio
async def test_deadline_stops_retries(clock):
    router, stubs, _, route = make(
        clock,
        a=[Unavailable("x", status=503)] * 2,
        b=[Unavailable("x", status=503)] * 2,
        resilience={"request_deadline_seconds": 0.05, "retry_base_delay_seconds": 1},
    )

    async def slow_sleep(seconds):
        clock.advance(seconds)

    router.sleep = slow_sleep
    with pytest.raises(NoTargetAvailable):
        await run(router, route)
    assert stubs["a"].calls + stubs["b"].calls <= 4


def test_readiness_needs_one_undrained_target(clock):
    router, *_ = make(clock, drained_a=True)
    assert router.has_usable_target()


class Hangs(Stub):
    """Never answers: uses its whole timeout, then times out."""

    def __init__(self, name, clock):
        super().__init__(name)
        self.clock = clock
        self.timeouts = []

    async def complete(self, model, messages, max_tokens, temperature, timeout):
        self.calls += 1
        self.timeouts.append(timeout)
        await self.clock.sleep(timeout)
        raise TimedOut(f"{self.name} timed out")


@pytest.mark.anyio
async def test_a_hung_provider_leaves_time_for_the_fallback(clock):
    # Defaults: 30 s provider timeout, 60 s request deadline, 2 attempts per target.
    router, _, metrics, route = make(clock)
    hung = Hangs("a", clock)
    router.states["a"].provider = hung
    started = clock()
    result = await run(router, route)
    assert result.provider == "b" and result.fallback
    assert hung.calls == 1, "a timeout is not retried on the same provider"
    assert hung.timeouts == [30]
    assert clock() - started <= 60
    assert value(metrics, "llm_gateway_provider_attempts_total", provider="a", model="ma",
                 result="timeout") == 1  # fmt: skip


@pytest.mark.anyio
async def test_an_unexpected_error_does_not_leave_the_trial_request_stuck(clock):
    down = [Unavailable("x", status=503)] * 3
    router, _, _, route = make(clock, a=[*down, RuntimeError("bug"), "back"])
    await run(router, route)
    await run(router, route)  # circuit opens
    clock.advance(30)
    with pytest.raises(RuntimeError):
        await run(router, route)  # the trial request blows up
    clock.advance(30)
    assert (await run(router, route)).provider == "a", "a new trial must be allowed"
