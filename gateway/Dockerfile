# syntax=docker/dockerfile:1
# Build from the repository root so the image ships the prompts that were merged:
#   docker build -f gateway/Dockerfile -t llm-gateway:dev .
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY gateway/pyproject.toml gateway/uv.lock gateway/README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY gateway/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.13-slim
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin gateway
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY prompts /app/prompts
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GATEWAY_PROMPTS_DIR=/app/prompts
USER 10001
EXPOSE 8080
CMD ["python", "-m", "llm_gateway"]
