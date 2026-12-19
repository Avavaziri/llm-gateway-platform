# llm-gateway (service)

The Python service behind the Helm chart. See the repository README for the whole platform.

```bash
uv sync
uv run pytest            # unit and API tests, no network
uv run ruff check .
GATEWAY_AUTH=disabled GATEWAY_CONFIG=../examples/local-config.yaml \
  GATEWAY_PROMPTS_DIR=../prompts uv run python -m llm_gateway
```
