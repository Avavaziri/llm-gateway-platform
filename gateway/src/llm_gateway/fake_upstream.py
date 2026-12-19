"""A fake LLM provider for tests and game days. Not for production traffic.

Speaks both wire protocols the gateway uses (Anthropic /v1/messages and OpenAI
/v1/chat/completions), so the end-to-end tests exercise the real adapters over HTTP.
Faults are switched at runtime, which is how the e2e suite and the failover drill in the
playbook simulate an outage or a 429 storm without touching a real provider:

  POST /_fault  {"mode": "none" | "error" | "rate_limit" | "slow" | "quota",
                 "status": 503, "retry_after": 30, "delay_seconds": 5}
                "quota" is out of credit: a 400 on the Anthropic API, a 429
                insufficient_quota on the OpenAI API, as the real providers answer.
  GET  /_stats  request counts by status
  POST /_reset  clear the fault and the counts

Run: FAKE_NAME=primary python -m llm_gateway.fake_upstream
"""

from __future__ import annotations

import asyncio
import os
from collections import Counter
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


class Fault(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["none", "error", "rate_limit", "slow", "quota"] = "none"
    status: int = Field(default=503, ge=400, le=599)
    retry_after: float | None = Field(default=None, ge=0, le=3600)
    delay_seconds: float = Field(default=5, ge=0, le=120)


def create_fake(name: str, required_key: str | None = None) -> FastAPI:
    app = FastAPI(title=f"fake-upstream-{name}", docs_url=None, redoc_url=None, openapi_url=None)
    state = {"fault": Fault(), "counts": Counter()}

    def reply_text(messages: list[dict]) -> str:
        last = next((m for m in reversed(messages) if m.get("role") == "user"), {})
        content = last.get("content", "")
        if isinstance(content, list):
            content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
        return f"[{name}] reply to: {str(content)[:60]}"

    async def gate(request: Request, protocol: str) -> JSONResponse | None:
        if required_key:
            got = request.headers.get("x-api-key") or request.headers.get(
                "authorization", ""
            ).removeprefix("Bearer ")
            if got != required_key:
                state["counts"][401] += 1
                return JSONResponse({"error": {"type": "authentication_error"}}, status_code=401)
        fault: Fault = state["fault"]
        if fault.mode == "slow":
            # Counted on arrival, so a request still held when a test ends is not
            # counted in the next one.
            state["counts"][200] += 1
            await asyncio.sleep(fault.delay_seconds)
            return None
        if fault.mode == "error":
            state["counts"][fault.status] += 1
            return JSONResponse({"error": {"type": "api_error"}}, status_code=fault.status)
        elif fault.mode == "quota" and protocol == "anthropic":
            # Out of credit, as Anthropic reports it: a 400, not a 429.
            state["counts"][400] += 1
            body = {
                "type": "error",
                "error": {
                    "type": "invalid_request_error",
                    "message": "Your credit balance is too low to access the Anthropic API.",
                },
            }
            return JSONResponse(body, status_code=400)
        elif fault.mode in ("rate_limit", "quota"):
            state["counts"][429] += 1
            headers = {}
            if fault.retry_after is not None and fault.mode == "rate_limit":
                headers["retry-after"] = str(int(fault.retry_after))
            code = "rate_limit_error" if fault.mode == "rate_limit" else "insufficient_quota"
            body = (
                {"type": "error", "error": {"type": code}}
                if protocol == "anthropic"
                else {"error": {"code": code, "type": "requests"}}
            )
            return JSONResponse(body, status_code=429, headers=headers)
        state["counts"][200] += 1
        return None

    @app.post("/v1/messages")
    async def anthropic(request: Request):
        if (denied := await gate(request, "anthropic")) is not None:
            return denied
        body = await request.json()
        return {
            "id": "msg_fake",
            "type": "message",
            "role": "assistant",
            "model": body.get("model", "fake"),
            "content": [{"type": "text", "text": reply_text(body.get("messages", []))}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 12, "output_tokens": 8},
        }

    @app.post("/v1/chat/completions")
    async def openai(request: Request):
        if (denied := await gate(request, "openai")) is not None:
            return denied
        body = await request.json()
        return {
            "id": "chatcmpl-fake",
            "object": "chat.completion",
            "model": body.get("model", "fake"),
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": reply_text(body.get("messages", [])),
                    },
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
        }

    @app.post("/_fault")
    async def set_fault(fault: Fault):
        state["fault"] = fault
        return {"fault": fault.model_dump()}

    @app.get("/_stats")
    async def stats():
        counts = state["counts"]
        return {
            "name": name,
            "requests": sum(counts.values()),
            "by_status": {str(k): v for k, v in sorted(counts.items())},
        }

    @app.post("/_reset")
    async def reset():
        state["fault"] = Fault()
        state["counts"].clear()
        return {"ok": True}

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    return app


def main() -> None:
    import uvicorn

    app = create_fake(os.environ.get("FAKE_NAME", "fake"), os.environ.get("FAKE_REQUIRED_KEY"))
    uvicorn.run(
        app,
        host=os.environ.get("FAKE_HOST", "0.0.0.0"),  # noqa: S104
        port=int(os.environ.get("FAKE_PORT", "8080")),
        access_log=False,
    )


if __name__ == "__main__":
    main()
