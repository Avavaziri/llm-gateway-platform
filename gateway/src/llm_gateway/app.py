"""HTTP API.

POST /v1/prompts/{name}/run  run a prompt from git with variables (the main way in)
POST /v1/chat/completions    OpenAI-compatible; `model` names a route, not a model
GET  /v1/prompts             prompt names, versions and content hashes
GET  /healthz /readyz        liveness and readiness
GET  /metrics                Prometheus
"""

from __future__ import annotations

import hmac
import logging
import math
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from . import telemetry
from .config import GatewayConfig, load_config
from .metrics import Metrics
from .prompts import Prompt, PromptError, load_prompts
from .providers import BadRequest, Provider, build_provider
from .router import NoTargetAvailable, Router

log = logging.getLogger("llm_gateway")

MAX_TEXT = 100_000


class ApiError(Exception):
    def __init__(self, status: int, kind: str, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.message = message
        self.retry_after = retry_after


class RunMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str | None = Field(default=None, max_length=200)
    session_id: str | None = Field(default=None, max_length=200)
    tags: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=20)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variables: dict[str, Annotated[str, Field(max_length=MAX_TEXT)]] = Field(default_factory=dict)
    metadata: RunMetadata = Field(default_factory=RunMetadata)


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=MAX_TEXT)


class ChatRequest(BaseModel):
    # OpenAI clients send many optional fields; unknown ones are ignored.
    model_config = ConfigDict(extra="ignore")
    model: str = Field(max_length=200)
    messages: list[ChatMessage] = Field(min_length=1, max_length=200)
    max_tokens: int | None = Field(default=None, ge=1, le=64_000)
    max_completion_tokens: int | None = Field(default=None, ge=1, le=64_000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    stream: bool = False


@dataclass
class Settings:
    config_path: str
    prompts_dir: str
    client_tokens: tuple[str, ...]
    auth_required: bool

    @classmethod
    def from_env(cls) -> Settings:
        raw = os.environ.get("GATEWAY_CLIENT_TOKENS", "")
        tokens = tuple(t.strip() for t in raw.replace("\n", ",").split(",") if t.strip())
        auth = os.environ.get("GATEWAY_AUTH", "required").strip().lower()
        if auth not in ("required", "disabled"):
            raise ValueError("GATEWAY_AUTH must be 'required' or 'disabled'")
        if auth == "required" and not tokens:
            raise ValueError("GATEWAY_AUTH=required but GATEWAY_CLIENT_TOKENS is empty")
        return cls(
            config_path=os.environ.get("GATEWAY_CONFIG", "/etc/llm-gateway/config.yaml"),
            prompts_dir=os.environ.get("GATEWAY_PROMPTS_DIR", "/app/prompts"),
            client_tokens=tokens,
            auth_required=auth == "required",
        )


def _error(
    status: int,
    kind: str,
    message: str,
    retry_after: float | None = None,
    trace_id: str | None = None,
) -> JSONResponse:
    headers = {}
    if retry_after is not None:
        headers["Retry-After"] = str(math.ceil(retry_after))
    if trace_id:
        headers["x-trace-id"] = trace_id
    return JSONResponse(
        {"error": {"type": kind, "message": message}}, status_code=status, headers=headers
    )


def _trace_id(span: trace.Span) -> str | None:
    ctx = span.get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def create_app(
    config: GatewayConfig,
    prompts: dict[str, Prompt],
    *,
    client_tokens: tuple[str, ...] = (),
    auth_required: bool = True,
    http_client: httpx.AsyncClient | None = None,
    metrics: Metrics | None = None,
    router: Router | None = None,
) -> FastAPI:
    # The image carries every prompt in git; a deployment may define only some routes.
    unrouted = {n: p.route for n, p in prompts.items() if p.route not in config.routes}
    prompts = {n: p for n, p in prompts.items() if n not in unrouted}
    for name, route in sorted(unrouted.items()):
        log.warning("prompt %r is not served: its route %r is not configured", name, route)
    if auth_required and not client_tokens:
        raise ValueError("auth is required but no client tokens were given")

    metrics = metrics or Metrics()
    client = http_client or httpx.AsyncClient(
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
        follow_redirects=False,
    )
    if router is None:
        providers: dict[str, Provider] = {
            name: build_provider(pc, client) for name, pc in config.providers.items()
        }
        router = Router(config, providers, metrics)
    telemetry.register_provider_kinds({n: p.kind for n, p in config.providers.items()})

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        if http_client is None:
            await client.aclose()

    app = FastAPI(
        title="llm-gateway",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.router = router
    app.state.metrics = metrics

    def authorize(request: Request) -> None:
        if not auth_required:
            return
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise ApiError(401, "unauthorized", "missing bearer token")
        if not any(hmac.compare_digest(token.encode(), t.encode()) for t in client_tokens):
            raise ApiError(401, "unauthorized", "invalid bearer token")

    @app.exception_handler(ApiError)
    async def api_error(_request: Request, exc: ApiError):
        return _error(
            exc.status, exc.kind, exc.message, exc.retry_after, _trace_id(trace.get_current_span())
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        return _error(422, "invalid_request", f"{where}: {first.get('msg', 'invalid')}")

    async def run_route(
        request: Request,
        span_name: str,
        route_name: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float | None,
        attributes: dict,
    ) -> tuple:
        route = config.routes.get(route_name)
        if route is None:
            raise ApiError(404, "not_found", f"unknown route {route_name!r}")
        ctx = propagate.extract(request.headers)
        with telemetry.tracer().start_as_current_span(
            span_name,
            context=ctx,
            kind=SpanKind.SERVER,
            attributes={"llm_gateway.route": route_name, **attributes},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            trace_id = _trace_id(span)
            try:
                result = await router.complete(
                    route, messages, max_tokens=max_tokens, temperature=temperature
                )
            except NoTargetAvailable as exc:
                result_label = "rate_limited" if exc.status == 429 else "unavailable"
                metrics.requests.labels(route_name, result_label).inc()
                span.set_attribute("error.type", result_label)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                kind = "rate_limited" if exc.status == 429 else "providers_unavailable"
                raise ApiError(exc.status, kind, str(exc), exc.retry_after) from exc
            except BadRequest as exc:
                metrics.requests.labels(route_name, "bad_request").inc()
                span.set_attribute("error.type", "bad_request")
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                raise ApiError(400, "provider_rejected_request", str(exc)) from exc
            metrics.requests.labels(route_name, "ok").inc()
            span.set_attribute("llm_gateway.served_by", result.provider)
            span.set_attribute("llm_gateway.fallback", result.fallback)
            span.set_attribute("llm_gateway.attempts", len(result.attempts))
            return result, trace_id

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        if not router.has_usable_target():
            return JSONResponse({"status": "no usable provider"}, status_code=503)
        return {"status": "ready"}

    @app.get("/metrics")
    async def metrics_endpoint():
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/prompts", dependencies=[Depends(authorize)])
    async def list_prompts():
        return {
            "prompts": [
                {
                    "name": p.name,
                    "version": p.version,
                    "sha": p.sha,
                    "route": p.route,
                    "variables": list(p.variables),
                    "description": p.description,
                }
                for p in prompts.values()
            ],
            "not_served": [{"name": n, "route": r} for n, r in sorted(unrouted.items())],
        }

    @app.post("/v1/prompts/{name}/run", dependencies=[Depends(authorize)])
    async def run_prompt(name: str, body: RunRequest, request: Request, response: Response):
        prompt = prompts.get(name)
        if name in unrouted:
            raise ApiError(
                404,
                "not_found",
                f"prompt {name!r} needs route {unrouted[name]!r}, "
                "which this deployment does not define",
            )
        if prompt is None:
            raise ApiError(404, "not_found", f"unknown prompt {name!r}")
        try:
            messages = prompt.render(body.variables)
        except PromptError as exc:
            raise ApiError(422, "invalid_variables", str(exc)) from exc
        attributes = {
            "llm_gateway.prompt.name": prompt.name,
            "llm_gateway.prompt.version": prompt.version,
            "llm_gateway.prompt.sha": prompt.sha,
            "langfuse.trace.name": f"prompt {prompt.name}",
            "langfuse.trace.metadata.prompt_name": prompt.name,
            "langfuse.trace.metadata.prompt_version": str(prompt.version),
            "langfuse.trace.metadata.prompt_sha": prompt.sha,
        }
        meta = body.metadata
        if meta.user_id:
            attributes["user.id"] = meta.user_id
        if meta.session_id:
            attributes["session.id"] = meta.session_id
        if meta.tags:
            attributes["langfuse.trace.tags"] = meta.tags
        result, trace_id = await run_route(
            request,
            f"prompt {prompt.name}",
            prompt.route,
            messages,
            prompt.max_tokens,
            prompt.temperature,
            attributes,
        )
        if trace_id:
            response.headers["x-trace-id"] = trace_id
        c = result.completion
        return {
            "output": c.text,
            "prompt": {"name": prompt.name, "version": prompt.version, "sha": prompt.sha},
            "route": result.route,
            "provider": result.provider,
            "model": c.model,
            "fallback": result.fallback,
            "usage": {"input_tokens": c.input_tokens, "output_tokens": c.output_tokens},
            "finish_reason": c.finish_reason,
            "trace_id": trace_id,
        }

    @app.post("/v1/chat/completions", dependencies=[Depends(authorize)])
    async def chat(body: ChatRequest, request: Request, response: Response):
        if body.stream:
            raise ApiError(400, "unsupported", "streaming is not supported by this gateway")
        messages = [m.model_dump() for m in body.messages]
        max_tokens = body.max_completion_tokens or body.max_tokens or 1024
        result, trace_id = await run_route(
            request,
            f"chat {body.model}",
            body.model,
            messages,
            max_tokens,
            body.temperature,
            {},
        )
        if trace_id:
            response.headers["x-trace-id"] = trace_id
        c = result.completion
        return {
            "id": f"chatcmpl-{trace_id or 'untraced'}",
            "object": "chat.completion",
            "model": c.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": c.text},
                    "finish_reason": c.finish_reason,
                }
            ],
            "usage": {
                "prompt_tokens": c.input_tokens,
                "completion_tokens": c.output_tokens,
                "total_tokens": (c.input_tokens or 0) + (c.output_tokens or 0),
            },
            "x_gateway": {
                "provider": result.provider,
                "route": result.route,
                "fallback": result.fallback,
            },
        }

    return app


def app_from_env() -> FastAPI:
    settings = Settings.from_env()
    telemetry.setup()
    return create_app(
        load_config(settings.config_path),
        load_prompts(settings.prompts_dir),
        client_tokens=settings.client_tokens,
        auth_required=settings.auth_required,
    )
