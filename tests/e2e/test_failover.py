"""Failover drill: what docs/playbook.md promises, checked against a real deployment."""

from __future__ import annotations

import base64
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

import httpx
from conftest import Env

from llm_gateway.prompts import load_prompts

PROMPTS = load_prompts(Path(__file__).resolve().parents[2] / "prompts")


def test_ready_and_closed_to_strangers(env: Env) -> None:
    assert env.gateway.get("/readyz").status_code == 200
    stranger = httpx.post(
        str(env.gateway.base_url.join("/v1/chat/completions")),
        json={"model": "default", "messages": [{"role": "user", "content": "hi"}]},
        timeout=10,
    )
    assert stranger.status_code == 401


def test_the_served_prompts_are_the_ones_in_git(env: Env) -> None:
    listed = env.gateway.get("/v1/prompts").raise_for_status().json()["prompts"]
    served = {p["name"]: p for p in listed}
    assert set(served) == set(PROMPTS)
    for name, prompt in PROMPTS.items():
        assert (served[name]["version"], served[name]["sha"]) == (prompt.version, prompt.sha)


def test_happy_path_uses_the_primary(env: Env) -> None:
    prompt = PROMPTS["summarize-ticket"]
    response = env.gateway.post(
        "/v1/prompts/summarize-ticket/run",
        json={"variables": {"ticket_text": "The export button does nothing."}},
    )
    body = response.raise_for_status().json()
    assert body["provider"] == "primary"
    assert body["fallback"] is False
    assert body["output"].startswith("[primary]")
    assert body["prompt"] == {"name": prompt.name, "version": prompt.version, "sha": prompt.sha}
    # No header when tracing is off; with it on, the header and the body agree.
    assert response.headers.get("x-trace-id") == body["trace_id"]


def test_provider_outage_fails_over_and_the_circuit_stops_the_calls(env: Env) -> None:
    env.primary.fault("error", status=503)

    for _ in range(6):
        response = env.chat()
        assert response.status_code == 200, response.text
        meta = response.json()["x_gateway"]
        assert (meta["provider"], meta["fallback"]) == ("secondary", True)

    # Each pod tries the primary until its circuit opens, then stops calling it. (Checked
    # well inside breaker_open, before the circuit lets a trial request through.)
    calls_while_down = env.primary.requests()
    assert calls_while_down <= env.pods * env.breaker_threshold, calls_while_down
    for _ in range(6):
        assert env.chat().json()["x_gateway"]["provider"] == "secondary"
    assert env.primary.requests() == calls_while_down, "an open circuit must not call the primary"

    metrics = env.gateway.get("/metrics").text
    assert re.search(r'llm_gateway_circuit_state\{provider="primary"\} 1\.0', metrics)
    fallbacks = re.search(r"llm_gateway_fallbacks_total\{([^}]*)\} (\d+)", metrics)
    assert fallbacks and 'provider="secondary"' in fallbacks[1] and int(fallbacks[2]) >= 1

    # Recovery: once the primary is healthy, the half-open probe closes the circuit.
    env.primary.reset()
    env.wait_for_primary()


def test_a_hung_provider_fails_over_within_its_timeout(env: Env) -> None:
    # kind.tfvars gives the primary a 2 s timeout; the fake holds each request for 15 s.
    env.primary.fault("slow", delay_seconds=15)
    started = time.monotonic()
    response = env.chat()
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.text
    assert response.json()["x_gateway"]["provider"] == "secondary"
    assert elapsed < 10, f"took {elapsed:.1f}s: the hung provider was retried or waited out"


def test_429_cools_the_provider_down_instead_of_hammering_it(env: Env) -> None:
    env.primary.fault("rate_limit", retry_after=5)

    for _ in range(20):
        response = env.chat()
        assert response.status_code == 200, response.text
        assert response.json()["x_gateway"]["provider"] == "secondary"

    # One 429 per pod starts a cooldown; the other requests skip the primary.
    assert env.primary.requests() <= env.pods, env.primary.requests()


def test_quota_errors_fail_over_at_once(env: Env) -> None:
    env.primary.fault("quota")
    response = env.chat()
    assert response.status_code == 200
    assert response.json()["x_gateway"]["provider"] == "secondary"
    assert env.primary.requests() == 1, "a billing 429 must not be retried"


def test_a_bad_request_is_not_sent_to_the_fallback(env: Env) -> None:
    env.primary.fault("error", status=400)
    response = env.chat()
    assert response.status_code == 400
    assert response.json()["error"]["type"] == "provider_rejected_request"
    assert env.secondary.requests() == 0, "a broken request would fail on every provider"


def test_everything_rate_limited_returns_429_with_retry_after(env: Env) -> None:
    env.primary.fault("rate_limit", retry_after=3)
    env.secondary.fault("rate_limit", retry_after=3)
    response = env.chat()
    assert response.status_code == 429
    assert response.json()["error"]["type"] == "rate_limited"
    assert int(response.headers["retry-after"]) >= 1


def test_everything_down_returns_503_with_retry_after(env: Env) -> None:
    env.primary.fault("error", status=503)
    env.secondary.fault("error", status=503)
    response = env.chat()
    assert response.status_code == 503
    assert response.json()["error"]["type"] == "providers_unavailable"
    assert int(response.headers["retry-after"]) >= 1


def test_the_trace_reaches_the_backend(env: Env) -> None:
    trace_id = secrets.token_hex(16)
    response = env.chat(traceparent=f"00-{trace_id}-{secrets.token_hex(8)}-01")
    assert response.status_code == 200
    assert response.headers["x-trace-id"] == trace_id, "the caller's trace must be continued"

    mode = os.environ.get("E2E_TRACES", "none")
    if mode == "collector":
        _wait_for_trace_in_collector_logs(env, trace_id)
    elif mode == "langfuse":
        _wait_for_trace_in_langfuse(env, trace_id)


def _wait_for_trace_in_collector_logs(env: Env, trace_id: str) -> None:
    kubectl = shutil.which("kubectl")
    assert kubectl, "kubectl is needed to read the collector's log"

    def logged() -> bool:
        logs = subprocess.run(  # noqa: S603 - fixed arguments
            [kubectl, "-n", "observability", "logs", "deploy/otel-collector", "--tail=-1"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
        return trace_id in logs and "chat claude-sonnet-5-5" in logs

    env.wait_until(logged, 60, f"trace {trace_id} in the collector's log")


def _wait_for_trace_in_langfuse(env: Env, trace_id: str) -> None:
    # The v2 Observations API is Langfuse's real-time read path for OTLP data sent with
    # x-langfuse-ingestion-version: 4; the older /traces API can lag by minutes.
    base = os.environ["E2E_LANGFUSE_URL"].rstrip("/")
    public, secret = os.environ["E2E_LANGFUSE_PUBLIC_KEY"], os.environ["E2E_LANGFUSE_SECRET_KEY"]
    auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
    seen: dict = {"status": None, "rows": []}

    def stored() -> bool:
        r = httpx.get(
            f"{base}/api/public/v2/observations",
            params={"traceId": trace_id, "fields": "core,basic,model"},
            headers={"Authorization": f"Basic {auth}"},
            timeout=10,
        )
        seen["status"] = r.status_code
        if r.status_code != 200:
            seen["body"] = r.text[:300]
            return False
        seen["rows"] = r.json().get("data", [])
        return any(o.get("type") == "GENERATION" for o in seen["rows"])

    try:
        env.wait_until(stored, 180, f"trace {trace_id} with a generation in Langfuse")
    except AssertionError as exc:
        raise AssertionError(f"{exc}; last answer from Langfuse: {seen}") from None
    generation = next(o for o in seen["rows"] if o.get("type") == "GENERATION")
    model = generation.get("providedModelName") or generation.get("model")
    assert model == "claude-sonnet-5-5", generation
