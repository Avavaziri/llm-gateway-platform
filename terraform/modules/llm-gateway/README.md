# llm-gateway module

Installs the gateway chart on any Kubernetes cluster and creates the Secrets it needs.
It declares no provider blocks, so you can call it from your own root with whatever cluster
credentials you already use (EKS, GKE, AKS, kind, k3s...).

```hcl
module "gateway" {
  source = "github.com/Avavaziri/llm-gateway-platform//terraform/modules/llm-gateway?ref=v0.1.0"

  namespace = "llm-gateway"
  providers_config = {
    anthropic = { kind = "anthropic", base_url = "https://api.anthropic.com", api_key_env = "ANTHROPIC_API_KEY" }
    openai    = { kind = "openai", base_url = "https://api.openai.com/v1", api_key_env = "OPENAI_API_KEY" }
  }
  routes = {
    default = { targets = [
      { provider = "anthropic", model = "claude-sonnet-5-5" },
      { provider = "openai", model = "gpt-5-mini" },
    ] }
    # The prompts in prompts/ name a route; one with no route here is not served.
    fast = { targets = [{ provider = "openai", model = "gpt-5-mini" }] }
  }
  provider_api_keys = var.provider_api_keys # or existing_provider_secret
  client_tokens     = var.client_tokens     # or existing_client_secret
  otlp_endpoint     = module.observability.otlp_http_endpoint
}
```

What it checks before anything is installed:

- every route names a provider that exists, and every provider kind is `anthropic` or `openai`;
- every provider that is not drained has its API key;
- callers must authenticate unless you set `allow_unauthenticated = true` on purpose;
- a chart from a repository must have a pinned version.

Secrets: values passed in `provider_api_keys` and `client_tokens` end up in Terraform state,
so keep state encrypted, or manage the Secrets yourself (External Secrets, Vault, Sealed
Secrets) and pass `existing_provider_secret` / `existing_client_secret`. Secrets never appear
in Helm values.

Draining a provider (see `docs/playbook.md`): set `drained = true` on it and apply. The pods
roll, the provider is skipped, and its key is no longer required.

## Inputs

| Name | Default | What it is |
|---|---|---|
| `namespace` | (required) | Namespace to install into. |
| `providers_config` | (required) | Providers by name: `kind`, `base_url`, optional `api_key_env`, `auth_header`, `max_tokens_field`, `api_version`, `timeout_seconds`, `max_concurrency`, `drained`. |
| `routes` | (required) | Routes by name: ordered `targets` of `{provider, model}`, optional `attempts_per_target`. |
| `resilience` | `{}` | Overrides such as `breaker_open_seconds`, `retry_budget_ratio`, `request_deadline_seconds`. |
| `provider_api_keys` / `existing_provider_secret` | `{}` / `null` | API keys by env var name, or a Secret you manage. |
| `client_tokens` / `existing_client_secret` | `[]` / `null` | Caller tokens, or a Secret with a `tokens` key. |
| `allow_unauthenticated` | `false` | Run without caller tokens. |
| `otlp_endpoint` | `null` | Where to send traces. `null` turns tracing off. |
| `capture_content` | `NO_CONTENT` | `SPAN_ONLY` or `SPAN_AND_EVENT` record prompt text in traces. |
| `environment` | `dev` | `deployment.environment.name` on traces. |
| `image` | `ghcr.io/avavaziri/llm-gateway` | `repository`, optional `tag`, `pull_policy`. |
| `replicas` / `autoscaling` | `2` / `null` | Fixed pods, or `{min_replicas, max_replicas, target_cpu}`. |
| `chart_path` / `chart_repository` / `chart_version` | this repo's chart | Where the chart comes from. |
| `name`, `create_namespace`, `extra_values`, `wait`, `timeout_seconds` | | Release details. |

## Outputs

`service_url`, `service_name`, `namespace`, `release_name`, `chart_version`, `routes`,
`provider_secret_name`, `client_secret_name`, `helm_values`.

Tests: `terraform init -backend=false && terraform test` (mocked providers, no cluster).
