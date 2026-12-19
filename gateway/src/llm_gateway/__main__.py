"""Run with `python -m llm_gateway`. Host and port come from GATEWAY_HOST / GATEWAY_PORT."""

import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "llm_gateway.app:app_from_env",
        factory=True,
        host=os.environ.get("GATEWAY_HOST", "0.0.0.0"),  # noqa: S104 - container listens on all
        port=int(os.environ.get("GATEWAY_PORT", "8080")),
        proxy_headers=False,
        access_log=False,
        # Let calls in flight finish when the pod stops; the chart sets this.
        timeout_graceful_shutdown=int(os.environ.get("GATEWAY_SHUTDOWN_SECONDS", "60")),
    )


if __name__ == "__main__":
    main()
