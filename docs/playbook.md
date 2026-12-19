# Operational playbook

Three situations, each with what you will see, what the gateway is already doing about it,
and what to do. Every alert links to its section here. Commands assume the defaults from
`terraform/examples/platform` (gateway in namespace `llm-gateway`, collector in
`observability`); change them to match yours.

Useful once per incident:

```bash
kubectl -n llm-gateway port-forward svc/llm-gateway 8080:80   # gateway on localhost:8080
curl -s localhost:8080/metrics | grep -E 'circuit_state|drained|fallbacks_total|skips_total'
```

What the gateway does on its own, per provider and per pod:

| Provider answers | Gateway |
|---|---|
| 5xx, connection error | Retries with jittered backoff while the retry budget allows (20% of requests, burst 10), then the next target. 5 failures in a row open the circuit for 30 s; one trial request then decides whether it closes. |
| No answer within the provider's `timeout_seconds` | Next target at once, no retry; counts as a failure. While other targets remain, one attempt may use at most half the time left before the request deadline, so a hung provider still leaves time for the fallback. |
| 429 rate limit | No retry. Cools that provider down for its `Retry-After` (capped at 120 s; 1 s if absent) and goes to the next target at once. |
| Out of credit (OpenAI: 429 `insufficient_quota`; Anthropic: 400 or 402 about the credit balance or billing) | Next target at once; counts as a failure, so it opens the circuit. |
| 401, 402, 403, 404 | Next target; counts as a failure. Usually a bad key, model name or billing. |
| Any other 400 | Returned to the caller. The request is wrong, so another provider would refuse it too. |
| Too many requests in flight (`max_concurrency`) | Next target, without calling the provider. |
| Nothing left to try | 429 `rate_limited` if every target was rate limited, cooling down or full; otherwise 503 `providers_unavailable`. Both carry `Retry-After`. |

## Provider outage

**Alerts:** `LLMGatewayProviderCircuitOpen` (requests turned away by an open circuit on
any pod, for 2 minutes), `LLMGatewayHighFallbackRate`, and
`LLMGatewayRequestsFailing` (critical) if the fallback is not enough.

**Check:**

1. Is it them or us? Look at the provider's status page. Then the errors by kind:
   `sum by (provider, result) (rate(llm_gateway_provider_attempts_total[5m]))`.
   `unavailable` means they are failing; `misconfigured` (401/403/404/billing) usually means us:
   a rotated key, a retired model name, credit run out.
2. Is the fallback coping? `llm_gateway_requests_total{result="ok"}` should hold steady while
   `llm_gateway_fallbacks_total` rises. If `LLMGatewayRequestsFailing` fires too, the fallback
   is failing or rate limited: go to [429 rate limit cascade](#429-rate-limit-cascade).
3. One trace tells the story: open a recent one in Langfuse (prompt runs are named
   `prompt <name>`). You will see a failed `chat <model>` generation for the primary (with
   `error.type`), then the fallback's.

**Act:**

- Nothing, if the fallback serves and the outage is short: the circuit retries the primary
  every 30 s and closes on its own.
- **Drain** the provider if it is flapping (open, closed, open...) or will be down for long, so
  nothing waits on it. In your Terraform variables set `drained = true` on it and apply:

  ```hcl
  providers_config = {
    anthropic = { kind = "anthropic", base_url = "https://api.anthropic.com",
                  api_key_env = "ANTHROPIC_API_KEY", drained = true }
    ...
  }
  ```

  The pods roll (the config checksum changes), the provider gets no traffic, and its key is
  no longer required. `LLMGatewayProviderDrained` reminds you after an hour.
- If it was us (`misconfigured`): fix the key (rotate the Secret, then
  `kubectl -n llm-gateway rollout restart deploy/llm-gateway`) or the model name in `routes`.

**After:** undrain (`drained = false`, apply) and run [Failover verification](#failover-verification).

## 429 rate limit cascade

**Alerts:** `LLMGatewayProviderRateLimited`, `LLMGatewayRetryBudgetExhausted`, and callers
seeing 429s from the gateway.

How it cascades: the primary starts rate limiting, so its traffic moves to the fallback, which
now gets its own traffic plus the primary's and starts rate limiting too. Callers get 429s; if
they retry at once, the load climbs again. The gateway limits the damage: a rate-limited
provider is not retried but cooled down for its `Retry-After`, retries are capped by the retry
budget, and the caller gets a `Retry-After` header.

**Check:**

1. Which provider limits first, and how hard:
   `sum by (provider) (rate(llm_gateway_provider_attempts_total{result="rate_limited"}[5m]))`.
2. Is it requests or tokens? `sum by (provider) (rate(llm_gateway_tokens_total[5m]))` against
   your provider limits. One caller often explains it: group Langfuse traces by user or tag.
3. Callers honouring `Retry-After`? A request rate that does not fall after 429s means no.

**Act, quickest first:**

1. Make the caller back off (honour `Retry-After`, add jitter) or cap it.
2. Protect the fallback: lower its `max_concurrency`. It then sheds the excess (fast 429 to the
   caller, `skips_total{reason="saturated"}`) instead of tripping a provider-wide limit that
   would also hit your normal traffic.
3. Split traffic: send bulk or low-priority work through its own route to a different provider
   or model, so it cannot starve the main route.
4. Add a third target to the route, or raise the limit with the provider.

Do not raise retries or the retry budget: during a cascade they add load to the providers that
are already refusing it.

## Failover verification

Run after changing routes, providers or keys, after an incident, and as a regular game day.
Failover that has not been tested recently should be treated as broken.

**Automated, every pull request.** CI applies `terraform/examples/platform` to a kind cluster
with two fake providers and runs `tests/e2e`: provider outage with the circuit opening and
closing again, 429 cooldown, quota error, a bad request not cascading, everything down,
everything rate limited, the trace reaching the backend, and a drained provider getting no
traffic. The same drill runs against any cluster that has the fakes from
`tests/e2e/fakes.yaml`:

```bash
kubectl -n llm-gateway port-forward svc/llm-gateway 8080:80 &
kubectl -n llm-fakes port-forward svc/fake-primary 8081:80 &
kubectl -n llm-fakes port-forward svc/fake-secondary 8082:80 &
E2E_GATEWAY_URL=http://127.0.0.1:8080 E2E_GATEWAY_TOKEN=... \
E2E_PRIMARY_URL=http://127.0.0.1:8081 E2E_SECONDARY_URL=http://127.0.0.1:8082 \
E2E_BREAKER_THRESHOLD=3 E2E_BREAKER_OPEN=10 \
  uv run --project gateway pytest tests/e2e
```

**With real providers, in staging or a quiet hour in production:**

1. Note the baseline: `curl -s localhost:8080/metrics | grep fallbacks_total`.
2. Drain the primary of one route (see [Provider outage](#provider-outage)) and apply.
3. Send a request and check the answer came from the fallback:

   ```bash
   curl -s localhost:8080/v1/chat/completions -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"model":"default","messages":[{"role":"user","content":"Say OK"}]}' | jq .x_gateway
   # expect "provider": "<fallback>", "fallback": true
   ```

4. Check `/readyz` is 200, `llm_gateway_provider_drained{provider="<primary>"} 1`, and the
   trace in Langfuse shows the fallback's generation.
5. Undrain, apply, send the request again: `"fallback": false`.

Write down the date and the result; `LLMGatewayProviderDrained` catches a forgotten step 5.
