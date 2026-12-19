import email.utils

import httpx
import pytest

from llm_gateway.config import ProviderConfig
from llm_gateway.providers import (
    AnthropicProvider,
    BadRequest,
    Misconfigured,
    OpenAIProvider,
    RateLimited,
    TimedOut,
    Unavailable,
    classify,
    parse_retry_after,
)

MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]


def anthropic(monkeypatch, **kw):
    monkeypatch.setenv("A_KEY", "secret-a")
    cfg = ProviderConfig(
        name="a", kind="anthropic", base_url="https://x", api_key_env="A_KEY", **kw
    )
    return AnthropicProvider(cfg, httpx.AsyncClient())


def openai(monkeypatch, **kw):
    monkeypatch.setenv("O_KEY", "secret-o")
    cfg = ProviderConfig(
        name="o", kind="openai", base_url="https://y/v1", api_key_env="O_KEY", **kw
    )
    return OpenAIProvider(cfg, httpx.AsyncClient())


def test_anthropic_request_moves_system_out_and_drops_temperature(monkeypatch):
    url, headers, body = anthropic(monkeypatch).build_request("m", MSGS, 100, 0.3)
    assert url == "https://x/v1/messages"
    assert headers["x-api-key"] == "secret-a"
    assert headers["anthropic-version"] == "2026-10-21"
    assert body == {
        "model": "m",
        "max_tokens": 100,
        "system": "sys",
        "messages": [{"role": "user", "content": "hi"}],
    }


def test_anthropic_old_api_version_keeps_temperature(monkeypatch):
    _, headers, body = anthropic(monkeypatch, api_version="2023-06-01").build_request(
        "m", MSGS, 100, 0.3
    )
    assert headers["anthropic-version"] == "2023-06-01" and body["temperature"] == 0.3


def test_openai_request_uses_bearer_and_configured_token_field(monkeypatch):
    url, headers, body = openai(monkeypatch).build_request("m", MSGS, 64, None)
    assert url == "https://y/v1/chat/completions"
    assert headers["Authorization"] == "Bearer secret-o"
    assert body["max_completion_tokens"] == 64 and "temperature" not in body


def test_openai_compatible_with_api_key_header(monkeypatch):
    _, headers, body = openai(
        monkeypatch, auth_header="api-key", max_tokens_field="max_tokens"
    ).build_request("m", MSGS, 8, 0.5)
    assert headers == {"api-key": "secret-o"} and body["max_tokens"] == 8
    assert body["temperature"] == 0.5


def test_missing_key_fails_fast_unless_drained(monkeypatch):
    monkeypatch.delenv("NOPE", raising=False)
    cfg = ProviderConfig(name="o", kind="openai", base_url="https://y", api_key_env="NOPE")
    with pytest.raises(ValueError, match="NOPE"):
        OpenAIProvider(cfg, httpx.AsyncClient())
    drained = ProviderConfig(
        name="o", kind="openai", base_url="https://y", api_key_env="NOPE", drained=True
    )
    OpenAIProvider(drained, httpx.AsyncClient())


def resp(status, json=None, headers=None):
    return httpx.Response(status, json=json or {}, headers=headers or {})


@pytest.mark.parametrize(
    "status, cls",
    [
        (429, RateLimited),
        (500, Unavailable),
        (503, Unavailable),
        (529, Unavailable),
        (408, Unavailable),
        (401, Misconfigured),
        (404, Misconfigured),
        (400, BadRequest),
        (422, BadRequest),
    ],
)
def test_classify_status_codes(status, cls):
    assert isinstance(classify(resp(status), "p"), cls)


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"code": "insufficient_quota"}},
        {
            "type": "error",
            "error": {
                "type": "rate_limit_error",
                "details": {"error_code": "enforced_spend_limit_reached"},
            },
        },
    ],
)
def test_quota_429s_fail_over_instead_of_waiting(body):
    assert isinstance(classify(resp(429, body), "p"), Misconfigured)


def test_retry_after_forms():
    assert parse_retry_after(httpx.Headers({"retry-after": "7"})) == 7
    assert parse_retry_after(httpx.Headers({"retry-after-ms": "1500", "retry-after": "9"})) == 1.5
    date = email.utils.formatdate(1_000_030, usegmt=True)
    assert parse_retry_after(httpx.Headers({"retry-after": date}), now=1_000_000) == 30
    assert parse_retry_after(httpx.Headers({"retry-after": "soon"})) is None
    assert parse_retry_after(httpx.Headers({})) is None


@pytest.mark.anyio
async def test_complete_parses_both_protocols(monkeypatch):
    def handler(request: httpx.Request):
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                json={
                    "model": "claude-x",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Hel"}, {"type": "text", "text": "lo"}],
                    "usage": {"input_tokens": 5, "output_tokens": 2},
                },
            )
        return httpx.Response(
            200,
            json={
                "model": "gpt-x",
                "usage": {"prompt_tokens": 4, "completion_tokens": 3},
                "choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}],
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    a = anthropic(monkeypatch)
    a.client = client
    o = openai(monkeypatch)
    o.client = client
    ca = await a.complete("m", MSGS, 10, None, timeout=5)
    co = await o.complete("m", MSGS, 10, None, timeout=5)
    assert (ca.text, ca.model, ca.input_tokens, ca.output_tokens, ca.finish_reason) == (
        "Hello",
        "claude-x",
        5,
        2,
        "end_turn",
    )
    assert (co.text, co.model, co.input_tokens, co.output_tokens, co.finish_reason) == (
        "Hi",
        "gpt-x",
        4,
        3,
        "stop",
    )


@pytest.mark.anyio
async def test_transport_errors_and_garbage_become_unavailable(monkeypatch):
    def boom(request):
        raise httpx.ConnectError("refused")

    o = openai(monkeypatch)
    o.client = httpx.AsyncClient(transport=httpx.MockTransport(boom))
    with pytest.raises(Unavailable, match="request failed: ConnectError"):
        await o.complete("m", MSGS, 10, None, timeout=5)
    o.client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"unexpected": True}))
    )
    with pytest.raises(Unavailable, match="could not read"):
        await o.complete("m", MSGS, 10, None, timeout=5)


def reply(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://x"))


def test_billing_problems_fail_over_instead_of_reaching_the_caller():
    billing = {"type": "error", "error": {"type": "billing_error", "message": "card declined"}}
    assert isinstance(classify(reply(402, billing), "a"), Misconfigured)
    low_credit = {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": "Your credit balance is too low to access the Anthropic API.",
        },
    }
    assert isinstance(classify(reply(400, low_credit), "a"), Misconfigured)
    wrong = {"type": "error", "error": {"type": "invalid_request_error", "message": "bad role"}}
    assert isinstance(classify(reply(400, wrong), "a"), BadRequest)


@pytest.mark.anyio
async def test_a_timeout_is_its_own_kind_and_other_http_errors_are_unavailable(monkeypatch):
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    o = openai(monkeypatch)
    o.client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
    with pytest.raises(TimedOut):
        await o.complete("m", MSGS, 10, None, timeout=5)

    def garbled(request):
        raise httpx.DecodingError("bad gzip", request=request)

    o.client = httpx.AsyncClient(transport=httpx.MockTransport(garbled))
    with pytest.raises(Unavailable, match="DecodingError"):
        await o.complete("m", MSGS, 10, None, timeout=5)
