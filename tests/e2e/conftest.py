"""Shared set-up for the end-to-end failover drill.

The drill talks to a running gateway and the two fake providers in fakes.yaml. CI reaches
them through kubectl port-forward; you can point it at a staging cluster the same way.

Environment:
  E2E_GATEWAY_URL, E2E_GATEWAY_TOKEN       the gateway and a caller token
  E2E_PRIMARY_URL, E2E_SECONDARY_URL       the fake providers' control address
  E2E_GATEWAY_PODS                         gateway replicas (bounds below scale with it)
  E2E_BREAKER_THRESHOLD, E2E_BREAKER_OPEN  the resilience settings the gateway runs with
  E2E_TRACES                               collector, langfuse or none
  E2E_REQUIRED=1                           fail instead of skip when the URLs are missing
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx
import pytest


@dataclass
class Fake:
    name: str
    client: httpx.Client

    def fault(self, mode: str, **kwargs: object) -> None:
        self.client.post("/_fault", json={"mode": mode, **kwargs}).raise_for_status()

    def reset(self) -> None:
        self.client.post("/_reset").raise_for_status()

    def requests(self) -> int:
        return self.client.get("/_stats").raise_for_status().json()["requests"]


@dataclass
class Env:
    gateway: httpx.Client
    primary: Fake
    secondary: Fake
    pods: int
    breaker_threshold: int
    breaker_open: float

    def chat(self, route: str = "default", text: str = "hello", **headers: str) -> httpx.Response:
        return self.gateway.post(
            "/v1/chat/completions",
            json={"model": route, "messages": [{"role": "user", "content": text}]},
            headers=headers,
        )

    def wait_until(self, check: Callable[[], bool], timeout: float, what: str) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return
            time.sleep(0.5)
        raise AssertionError(f"timed out after {timeout}s waiting for: {what}")

    def wait_for_primary(self) -> None:
        """Wait until the primary serves again: circuits closed, cooldowns over, on every pod."""

        def served_by_primary() -> bool:
            # Several requests, so each pod behind the Service gets a chance to recover.
            return all(
                self.chat().json().get("x_gateway", {}).get("provider") == "primary"
                for _ in range(self.pods * 2)
            )

        self.wait_until(served_by_primary, self.breaker_open * 4 + 30, "primary serving again")


def _setting(name: str) -> str | None:
    value = os.environ.get(name)
    if not value:
        if os.environ.get("E2E_REQUIRED") == "1":
            pytest.fail(f"{name} is not set")
        pytest.skip(f"{name} is not set: the e2e drill needs a running gateway")
    return value


@pytest.fixture(scope="session")
def env() -> Env:
    gateway_url = _setting("E2E_GATEWAY_URL")
    token = _setting("E2E_GATEWAY_TOKEN")
    primary = Fake("primary", httpx.Client(base_url=_setting("E2E_PRIMARY_URL"), timeout=10))
    secondary = Fake("secondary", httpx.Client(base_url=_setting("E2E_SECONDARY_URL"), timeout=10))
    gateway = httpx.Client(
        base_url=gateway_url, headers={"Authorization": f"Bearer {token}"}, timeout=90
    )
    return Env(
        gateway=gateway,
        primary=primary,
        secondary=secondary,
        pods=int(os.environ.get("E2E_GATEWAY_PODS", "2")),
        breaker_threshold=int(os.environ.get("E2E_BREAKER_THRESHOLD", "5")),
        breaker_open=float(os.environ.get("E2E_BREAKER_OPEN", "30")),
    )


@pytest.fixture(autouse=True)
def healthy_providers(env: Env):
    """Every test starts and ends with both providers healthy and serving."""
    env.primary.reset()
    env.secondary.reset()
    yield
    env.primary.reset()
    env.secondary.reset()
    env.wait_for_primary()
