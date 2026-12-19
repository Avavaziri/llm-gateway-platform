"""OpenTelemetry tracing for the whole request lifecycle.

One trace per gateway request, joined to the caller's trace when it sends a W3C
`traceparent`. Inside it, one client span per provider attempt (retries and failovers
included), named and tagged with the GenAI semantic conventions, so any OTLP backend can
show it: Langfuse, LangSmith, Braintrust, Jaeger, Tempo. The OpenTelemetry Collector in
the observability module decides where the spans go; the gateway only speaks OTLP.

Prompt text and model output are recorded only when OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT
is SPAN_ONLY or SPAN_AND_EVENT (default NO_CONTENT), because they can hold personal data.
A few `langfuse.*` attributes are added so Langfuse names and groups traces nicely; other
backends keep them as plain attributes.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, SpanKind, Status, StatusCode

from .providers import Completion

TRACER_NAME = "llm_gateway"
CAPTURE_ENV = "OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT"

_provider_kinds: dict[str, str] = {}


def capture_content() -> bool:
    return os.environ.get(CAPTURE_ENV, "NO_CONTENT").strip().upper() in (
        "SPAN_ONLY",
        "SPAN_AND_EVENT",
    )


def setup(service_name: str = "llm-gateway") -> TracerProvider | None:
    """Export spans over OTLP/HTTP when OTEL_EXPORTER_OTLP_ENDPOINT is set; else no-op."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") and not os.environ.get(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"
    ):
        return None
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    resource = Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", service_name)})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return provider


def register_provider_kinds(kinds: dict[str, str]) -> None:
    _provider_kinds.clear()
    _provider_kinds.update(kinds)


def tracer() -> trace.Tracer:
    return trace.get_tracer(TRACER_NAME)


def _messages_json(messages: list[dict[str, str]]) -> str:
    return json.dumps(
        [
            {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]}
            for m in messages
        ],
        ensure_ascii=False,
    )


@contextmanager
def provider_span(
    provider: str,
    model: str,
    max_tokens: int,
    temperature: float | None,
    attempt: int,
    messages: list[dict[str, str]],
) -> Iterator[Span]:
    attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": _provider_kinds.get(provider, provider),
        "gen_ai.request.model": model,
        "gen_ai.request.max_tokens": max_tokens,
        "langfuse.observation.type": "generation",
        "llm_gateway.provider": provider,
        "llm_gateway.attempt": attempt,
    }
    if temperature is not None:
        attributes["gen_ai.request.temperature"] = temperature
    if capture_content():
        attributes["gen_ai.input.messages"] = _messages_json(messages)
    with tracer().start_as_current_span(
        f"chat {model}",
        kind=SpanKind.CLIENT,
        attributes=attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except Exception as exc:
            span.set_attribute("error.type", getattr(exc, "kind", "_OTHER"))
            span.set_attribute("langfuse.observation.level", "ERROR")
            status = getattr(exc, "status", None)
            if status is not None:
                span.set_attribute("http.response.status_code", status)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise


def record_completion(span: Span, completion: Completion) -> None:
    span.set_attribute("gen_ai.response.model", completion.model)
    if completion.input_tokens is not None:
        span.set_attribute("gen_ai.usage.input_tokens", completion.input_tokens)
    if completion.output_tokens is not None:
        span.set_attribute("gen_ai.usage.output_tokens", completion.output_tokens)
    if completion.finish_reason:
        span.set_attribute("gen_ai.response.finish_reasons", [completion.finish_reason])
    if capture_content():
        span.set_attribute(
            "gen_ai.output.messages",
            _messages_json([{"role": "assistant", "content": completion.text}]),
        )
