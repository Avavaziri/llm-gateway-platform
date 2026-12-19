"""Prometheus metrics. Names here are used by the chart's alert rules and the playbook."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

BREAKER_STATE_VALUE = {"closed": 0, "open": 1, "half_open": 2}


class Metrics:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        r = self.registry
        self.requests = Counter(
            "llm_gateway_requests_total",
            "Gateway requests by route and result (ok, rate_limited, unavailable, bad_request).",
            ["route", "result"],
            registry=r,
        )
        self.fallbacks = Counter(
            "llm_gateway_fallbacks_total",
            "Requests served by a provider other than the route's first choice.",
            ["route", "provider"],
            registry=r,
        )
        self.attempts = Counter(
            "llm_gateway_provider_attempts_total",
            "Calls to providers by result (ok, rate_limited, unavailable, misconfigured, "
            "bad_request).",
            ["provider", "model", "result"],
            registry=r,
        )
        self.skips = Counter(
            "llm_gateway_provider_skips_total",
            "Times a provider was skipped without a call, by reason (drained, circuit_open, "
            "cooldown, saturated, retry_budget).",
            ["provider", "reason"],
            registry=r,
        )
        self.latency = Histogram(
            "llm_gateway_provider_latency_seconds",
            "Provider call latency, successful calls only.",
            ["provider", "model"],
            registry=r,
            buckets=(0.25, 0.5, 1, 2, 4, 8, 15, 30, 60),
        )
        self.tokens = Counter(
            "llm_gateway_tokens_total",
            "Tokens reported by providers.",
            ["provider", "model", "direction"],
            registry=r,
        )
        self.breaker_state = Gauge(
            "llm_gateway_circuit_state",
            "Circuit breaker state per provider: 0 closed, 1 open, 2 half open.",
            ["provider"],
            registry=r,
        )
        self.in_flight = Gauge(
            "llm_gateway_provider_in_flight",
            "Calls in flight per provider.",
            ["provider"],
            registry=r,
        )
        self.drained = Gauge(
            "llm_gateway_provider_drained",
            "1 when a provider is drained by configuration.",
            ["provider"],
            registry=r,
        )
