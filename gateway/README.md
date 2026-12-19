# llm-gateway (service)

The Python service behind the Helm chart. See the repository README for the whole platform.

```bash
uv sync
uv run pytest            # unit and API tests, no network
uv run ruff check .. && uv run ruff format --check ..
```

Run it locally against the two fake providers (three terminals):

```bash
FAKE_NAME=primary FAKE_REQUIRED_KEY=k1 FAKE_HOST=127.0.0.1 FAKE_PORT=18081 \
  uv run python -m llm_gateway.fake_upstream
FAKE_NAME=secondary FAKE_REQUIRED_KEY=k2 FAKE_HOST=127.0.0.1 FAKE_PORT=18082 \
  uv run python -m llm_gateway.fake_upstream
GATEWAY_CONFIG=local-config.example.yaml GATEWAY_PROMPTS_DIR=../prompts \
  GATEWAY_CLIENT_TOKENS=local-token PRIMARY_KEY=k1 SECONDARY_KEY=k2 \
  GATEWAY_HOST=127.0.0.1 GATEWAY_PORT=18080 uv run python -m llm_gateway
```

Then `curl -s localhost:18080/v1/chat/completions -H 'Authorization: Bearer local-token'
-H 'Content-Type: application/json' -d '{"model":"default","messages":[{"role":"user","content":"hi"}]}'`.
Switch on a fault with `curl -s localhost:18081/_fault -d '{"mode":"error","status":503}'
-H 'Content-Type: application/json'` and watch the next answer come from the secondary.
