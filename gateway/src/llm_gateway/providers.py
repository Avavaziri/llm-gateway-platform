"""Provider adapters: one small class per wire protocol.

`openai` covers OpenAI and any OpenAI-compatible server (Azure OpenAI v1, vLLM, Ollama,
Gemini's compatibility endpoint) through `base_url`, `auth_header` and `max_tokens_field`.
Each adapter turns HTTP failures into the error classes below, which the router uses
to decide between retrying, failing over and giving up.
"""

from __future__ import annotations

import email.utils
import os
import time
from dataclasses import dataclass

import httpx

from .config import ProviderConfig

# 2026-10-21 removed temperature/top_p/top_k; 2023-06-01 still accepts them.
ANTHROPIC_DEFAULT_VERSION = "2026-10-21"
# 429s that mean "out of credit", not "slow down": waiting will not help, so fail over.
QUOTA_CODES = {
    "insufficient_quota",
    "credit_balance_exhausted",
    "organization_usage_limit_exceeded",
    "billing_hard_limit_reached",
    "enforced_spend_limit_reached",
}


class ProviderError(Exception):
    """Base class. `kind` is a short label used in metrics and traces."""

    kind = "error"

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class RateLimited(ProviderError):
    kind = "rate_limited"

    def __init__(self, message: str, *, status: int | None, retry_after: float | None) -> None:
        super().__init__(message, status=status)
        self.retry_after = retry_after


class Unavailable(ProviderError):
    """5xx, overloaded, timeout or connection failure: worth retrying or failing over."""

    kind = "unavailable"


class TimedOut(Unavailable):
    """No answer in time. Not retried on the same provider: a hung provider would eat the
    whole request deadline."""

    kind = "timeout"


class Misconfigured(ProviderError):
    """401/402/403/404 and billing errors: our key, model name or credit is wrong for this
    provider. Fail over, don't retry."""

    kind = "misconfigured"


class BadRequest(ProviderError):
    """400/413/422: the request itself is wrong, so another provider would refuse it too."""

    kind = "bad_request"


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    finish_reason: str | None


def parse_retry_after(headers: httpx.Headers, now: float | None = None) -> float | None:
    """Seconds to wait, from retry-after-ms or retry-after (seconds or an HTTP date)."""
    ms = headers.get("retry-after-ms")
    if ms:
        try:
            return max(0.0, float(ms) / 1000)
        except ValueError:
            pass
    value = headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - (now if now is not None else time.time()))


def _error_codes(response: httpx.Response) -> set[str]:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return set()
    if not isinstance(error, dict):
        return set()
    details = error.get("details") if isinstance(error.get("details"), dict) else {}
    return {str(v) for v in (error.get("code"), error.get("type"), details.get("error_code")) if v}


def _is_billing_error(response: httpx.Response) -> bool:
    # Anthropic: 402 billing_error, and historically a 400 "credit balance is too low".
    if "billing_error" in _error_codes(response):
        return True
    try:
        error = response.json().get("error") or {}
        message = str(error.get("message", "")) if isinstance(error, dict) else ""
    except ValueError:
        return False
    return "credit balance" in message.lower()


def classify(response: httpx.Response, provider: str) -> ProviderError:
    status = response.status_code
    detail = f"{provider} returned HTTP {status}"
    if status == 402 or (status in (400, 403) and _is_billing_error(response)):
        return Misconfigured(f"{detail} (billing or credit problem)", status=status)
    if status == 429:
        if _error_codes(response) & QUOTA_CODES:
            return Misconfigured(f"{detail} (quota or spend limit reached)", status=status)
        return RateLimited(detail, status=status, retry_after=parse_retry_after(response.headers))
    if status in (408, 409) or status >= 500:
        # Anthropic uses 529 for "overloaded"; it lands here with the other 5xx.
        return Unavailable(detail, status=status)
    if status in (401, 403, 404):
        return Misconfigured(detail, status=status)
    return BadRequest(detail, status=status)


class Provider:
    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient) -> None:
        self.config = config
        self.client = client
        self.api_key = os.environ.get(config.api_key_env) if config.api_key_env else None
        if config.api_key_env and not self.api_key and not config.drained:
            raise ValueError(
                f"provider {config.name!r}: environment variable {config.api_key_env} is not set"
            )

    @property
    def name(self) -> str:
        return self.config.name

    async def complete(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float | None,
        timeout: float,
    ) -> Completion:
        url, headers, body = self.build_request(model, messages, max_tokens, temperature)
        try:
            response = await self.client.post(url, headers=headers, json=body, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise TimedOut(f"{self.name} timed out after {timeout:.1f}s") from exc
        except httpx.HTTPError as exc:
            raise Unavailable(f"{self.name} request failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise classify(response, self.name)
        try:
            return self.parse_response(response.json(), model)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise Unavailable(f"{self.name} returned a response we could not read") from exc

    def build_request(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float | None,
    ) -> tuple[str, dict[str, str], dict]:
        raise NotImplementedError

    def parse_response(self, data: dict, model: str) -> Completion:
        raise NotImplementedError


class AnthropicProvider(Provider):
    def build_request(self, model, messages, max_tokens, temperature):
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        body: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [m for m in messages if m["role"] != "system"],
        }
        if system:
            body["system"] = system
        version = self.config.api_version or ANTHROPIC_DEFAULT_VERSION
        if temperature is not None and version == "2023-06-01":
            body["temperature"] = temperature
        headers = {"anthropic-version": version, **self.config.extra_headers}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return f"{self.config.base_url}/v1/messages", headers, body

    def parse_response(self, data, model):
        text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        usage = data.get("usage") or {}
        return Completion(
            text=text,
            model=data.get("model", model),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            finish_reason=data.get("stop_reason"),
        )


class OpenAIProvider(Provider):
    def build_request(self, model, messages, max_tokens, temperature):
        body: dict = {
            "model": model,
            "messages": messages,
            self.config.max_tokens_field: max_tokens,
        }
        if temperature is not None:
            body["temperature"] = temperature
        headers = dict(self.config.extra_headers)
        if self.api_key:
            if self.config.auth_header.lower() == "authorization":
                headers["Authorization"] = f"Bearer {self.api_key}"
            else:
                headers[self.config.auth_header] = self.api_key
        return f"{self.config.base_url}/chat/completions", headers, body

    def parse_response(self, data, model):
        choice = data["choices"][0]
        usage = data.get("usage") or {}
        return Completion(
            text=choice["message"].get("content") or "",
            model=data.get("model", model),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            finish_reason=choice.get("finish_reason"),
        )


ADAPTERS: dict[str, type[Provider]] = {"anthropic": AnthropicProvider, "openai": OpenAIProvider}


def build_provider(config: ProviderConfig, client: httpx.AsyncClient) -> Provider:
    return ADAPTERS[config.kind](config, client)
