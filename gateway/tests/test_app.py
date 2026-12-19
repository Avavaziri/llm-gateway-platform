import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from llm_gateway.app import Settings, create_app
from llm_gateway.config import parse_config
from llm_gateway.prompts import load_prompts

PROMPTS = load_prompts(Path(__file__).resolve().parents[2] / "prompts")
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def config():
    return parse_config(
        {
            "providers": {
                "primary": {"kind": "anthropic", "base_url": "https://primary.test"},
                "secondary": {"kind": "openai", "base_url": "https://secondary.test/v1"},
            },
            "routes": {
                "default": {
                    "targets": [
                        {"provider": "primary", "model": "claude-test"},
                        {"provider": "secondary", "model": "gpt-test"},
                    ]
                },
                "fast": {"targets": [{"provider": "secondary", "model": "gpt-mini"}]},
            },
            "resilience": {"retry_base_delay_seconds": 0.001, "retry_max_delay_seconds": 0.001},
        }
    )


class Upstreams:
    """Both fake providers behind one httpx.MockTransport, with switchable faults."""

    def __init__(self):
        self.fault = {"primary": None, "secondary": None}
        self.seen = []

    def __call__(self, request: httpx.Request):
        who = "primary" if request.url.host == "primary.test" else "secondary"
        self.seen.append((who, json.loads(request.content)))
        fault = self.fault[who]
        if fault:
            return httpx.Response(fault[0], headers=fault[1], json={"error": {}})
        if who == "primary":
            return httpx.Response(
                200,
                json={
                    "model": "claude-test",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "from primary"}],
                    "usage": {"input_tokens": 10, "output_tokens": 4},
                },
            )
        return httpx.Response(
            200,
            json={
                "model": "gpt-test",
                "usage": {"prompt_tokens": 9, "completion_tokens": 3},
                "choices": [{"message": {"content": "from secondary"}, "finish_reason": "stop"}],
            },
        )


@pytest.fixture
def upstreams():
    return Upstreams()


@pytest.fixture
def client(upstreams):
    app = create_app(
        config(),
        PROMPTS,
        client_tokens=(TOKEN,),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(upstreams)),
    )
    with TestClient(app) as c:
        yield c


def run_ticket(client, headers=AUTH, **extra):
    return client.post(
        "/v1/prompts/summarize-ticket/run",
        headers=headers,
        json={"variables": {"ticket_text": "Charged twice"}, **extra},
    )


def test_requests_without_a_valid_token_are_refused(client):
    assert run_ticket(client, headers={}).status_code == 401
    assert run_ticket(client, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/healthz").status_code == 200  # probes need no token


def test_auth_required_without_tokens_refuses_to_start(monkeypatch):
    monkeypatch.delenv("GATEWAY_CLIENT_TOKENS", raising=False)
    monkeypatch.delenv("GATEWAY_AUTH", raising=False)
    with pytest.raises(ValueError, match="GATEWAY_CLIENT_TOKENS"):
        Settings.from_env()
    with pytest.raises(ValueError):
        create_app(config(), PROMPTS)


def test_prompt_run_returns_output_and_prompt_version(client, upstreams):
    r = run_ticket(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["output"] == "from primary" and body["provider"] == "primary"
    assert body["prompt"] == {
        "name": "summarize-ticket",
        "version": PROMPTS["summarize-ticket"].version,
        "sha": PROMPTS["summarize-ticket"].sha,
    }
    sent = upstreams.seen[0][1]
    assert "Charged twice" in sent["messages"][0]["content"]
    assert "system" in sent and r.headers["x-trace-id"] == body["trace_id"]


def test_primary_outage_fails_over(client, upstreams):
    upstreams.fault["primary"] = (503, {})
    body = run_ticket(client).json()
    assert body["provider"] == "secondary" and body["fallback"] is True
    metrics = client.get("/metrics").text
    assert 'llm_gateway_fallbacks_total{provider="secondary",route="default"} 1.0' in metrics


def test_everything_rate_limited_returns_429_with_retry_after(client, upstreams):
    upstreams.fault["primary"] = (429, {"retry-after": "12"})
    upstreams.fault["secondary"] = (429, {"retry-after": "3"})
    r = run_ticket(client)
    assert r.status_code == 429 and r.headers["Retry-After"] == "3"
    assert r.json()["error"]["type"] == "rate_limited"


def test_everything_down_returns_503(client, upstreams):
    upstreams.fault["primary"] = upstreams.fault["secondary"] = (500, {})
    r = run_ticket(client)
    assert r.status_code == 503 and int(r.headers["Retry-After"]) >= 1


def test_provider_400_is_passed_back_as_400(client, upstreams):
    upstreams.fault["primary"] = (400, {})
    assert run_ticket(client).status_code == 400
    assert all(who == "primary" for who, _ in upstreams.seen)


def test_unknown_prompt_and_wrong_variables(client):
    assert client.post("/v1/prompts/nope/run", headers=AUTH, json={}).status_code == 404
    r = client.post(
        "/v1/prompts/summarize-ticket/run", headers=AUTH, json={"variables": {"other": "x"}}
    )
    assert r.status_code == 422 and "missing" in r.json()["error"]["message"]


def test_chat_completions_is_openai_shaped(client):
    r = client.post(
        "/v1/chat/completions",
        headers=AUTH,
        json={"model": "fast", "messages": [{"role": "user", "content": "hi"}], "top_p": 1},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["choices"][0]["message"]["content"] == "from secondary"
    assert body["usage"]["total_tokens"] == 12 and body["x_gateway"]["route"] == "fast"


def test_chat_rejects_streaming_and_unknown_routes(client):
    msgs = [{"role": "user", "content": "hi"}]
    stream = client.post(
        "/v1/chat/completions",
        headers=AUTH,
        json={"model": "fast", "messages": msgs, "stream": True},
    )
    assert stream.status_code == 400
    unknown = client.post(
        "/v1/chat/completions", headers=AUTH, json={"model": "gpt-4", "messages": msgs}
    )
    assert unknown.status_code == 404


def test_list_prompts_and_readiness(client):
    names = {p["name"] for p in client.get("/v1/prompts", headers=AUTH).json()["prompts"]}
    assert names == set(PROMPTS)
    assert client.get("/readyz").json() == {"status": "ready"}


def test_prompts_whose_route_is_not_configured_are_not_served(caplog):
    only_default = parse_config(
        {
            "providers": {"p": {"kind": "openai", "base_url": "https://p"}},
            "routes": {"default": {"targets": [{"provider": "p", "model": "m"}]}},
        }
    )
    app = create_app(only_default, PROMPTS, auth_required=False)
    assert "'classify-intent' is not served: its route 'fast'" in caplog.text
    with TestClient(app) as c:
        listed = c.get("/v1/prompts").json()
        assert [p["name"] for p in listed["prompts"]] == ["summarize-ticket"]
        assert listed["not_served"] == [{"name": "classify-intent", "route": "fast"}]
        r = c.post("/v1/prompts/classify-intent/run", json={"variables": {"message": "hi"}})
        assert r.status_code == 404
        assert "needs route 'fast'" in r.json()["error"]["message"]


def attrs(span):
    return dict(span.attributes)


def test_trace_has_server_span_and_one_genai_span_per_attempt(client, upstreams, spans):
    upstreams.fault["primary"] = (503, {})
    traceparent = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    r = run_ticket(
        client,
        headers={**AUTH, "traceparent": traceparent},
        metadata={"user_id": "u1", "session_id": "s1", "tags": ["demo"]},
    )
    assert r.json()["trace_id"] == "0af7651916cd43dd8448eb211c80319c"  # joined caller's trace
    finished = spans.get_finished_spans()
    server = next(s for s in finished if s.name == "prompt summarize-ticket")
    calls = [s for s in finished if s.name.startswith("chat ")]
    assert [s.name for s in calls] == ["chat claude-test", "chat claude-test", "chat gpt-test"]
    a = attrs(server)
    assert a["llm_gateway.prompt.version"] == PROMPTS["summarize-ticket"].version
    assert a["llm_gateway.served_by"] == "secondary" and a["llm_gateway.fallback"] is True
    assert a["user.id"] == "u1" and a["session.id"] == "s1"
    assert a["langfuse.trace.name"] == "prompt summarize-ticket"
    failed, ok = attrs(calls[0]), attrs(calls[2])
    assert failed["error.type"] == "unavailable" and failed["gen_ai.provider.name"] == "anthropic"
    assert ok["gen_ai.provider.name"] == "openai" and ok["gen_ai.usage.input_tokens"] == 9
    assert ok["gen_ai.response.finish_reasons"] == ("stop",)
    assert all(c.parent.span_id == server.context.span_id for c in calls)
    assert "gen_ai.input.messages" not in ok  # content is off by default


def test_content_is_captured_only_when_switched_on(client, spans, monkeypatch):
    monkeypatch.setenv("OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT", "SPAN_ONLY")
    run_ticket(client)
    call = next(s for s in spans.get_finished_spans() if s.name.startswith("chat "))
    assert "Charged twice" in call.attributes["gen_ai.input.messages"]
    assert "from primary" in call.attributes["gen_ai.output.messages"]
