"""The playbook's drain step, checked: run with E2E_DRAINED=<provider> after applying the
gateway with that provider set to drained = true."""

from __future__ import annotations

import os

import pytest
from conftest import Env

DRAINED = os.environ.get("E2E_DRAINED")

pytestmark = pytest.mark.skipif(not DRAINED, reason="set E2E_DRAINED to the drained provider")


@pytest.fixture(autouse=True)
def healthy_providers(env: Env):
    # Overrides the shared fixture: with the primary drained it can never "serve again".
    env.primary.reset()
    env.secondary.reset()
    yield


def test_a_drained_provider_gets_no_traffic(env: Env) -> None:
    assert DRAINED == "primary", "this drill drains the primary"
    env.wait_until(
        lambda: (
            'llm_gateway_provider_drained{provider="primary"} 1.0'
            in env.gateway.get("/metrics").text
        ),
        30,
        "a gateway pod running with the primary drained",
    )
    for _ in range(10):
        response = env.chat()
        assert response.status_code == 200, response.text
        meta = response.json()["x_gateway"]
        assert (meta["provider"], meta["fallback"]) == ("secondary", True)
    assert env.primary.requests() == 0
    assert env.gateway.get("/readyz").status_code == 200, "one healthy provider left: still ready"

    metrics = env.gateway.get("/metrics").text
    assert 'llm_gateway_provider_drained{provider="primary"} 1.0' in metrics
