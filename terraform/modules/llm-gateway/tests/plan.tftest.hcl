# Unit tests: plan against mocked providers, so no cluster is needed.
# The e2e workflow applies the same module to a real kind cluster.

mock_provider "helm" {}
mock_provider "kubernetes" {}

variables {
  namespace = "llm"
  providers_config = {
    primary = { kind = "anthropic", base_url = "https://api.anthropic.com", api_key_env = "ANTHROPIC_API_KEY" }
    backup  = { kind = "openai", base_url = "https://api.openai.com/v1", api_key_env = "OPENAI_API_KEY", max_concurrency = 8 }
  }
  routes = {
    default = { targets = [
      { provider = "primary", model = "claude-sonnet-5-5" },
      { provider = "backup", model = "gpt-5-mini" },
    ] }
  }
  provider_api_keys = { ANTHROPIC_API_KEY = "test-a", OPENAI_API_KEY = "test-o" }
  client_tokens     = ["t1", "t2"]
}

run "values_reach_the_chart_without_null_keys" {
  command = plan

  assert {
    condition     = yamldecode(helm_release.this.values[0]).config.routes.default.targets[1].provider == "backup"
    error_message = "route order must be kept"
  }
  assert {
    condition     = sort(keys(yamldecode(helm_release.this.values[0]).config.providers.primary)) == sort(["api_key_env", "base_url", "drained", "kind"])
    error_message = "unset optional attributes must not be sent to the gateway"
  }
  assert {
    condition     = yamldecode(helm_release.this.values[0]).config.providers.backup.max_concurrency == 8
    error_message = "set attributes must be sent"
  }
  assert {
    condition     = yamldecode(helm_release.this.values[0]).fullnameOverride == "llm-gateway"
    error_message = "the Service must be named after the release so service_url is right"
  }
  assert {
    condition     = output.service_url == "http://llm-gateway.llm.svc.cluster.local"
    error_message = "unexpected service_url"
  }
}

run "keys_and_tokens_go_into_secrets_not_values" {
  command = plan

  assert {
    condition     = jsonencode(nonsensitive(kubernetes_secret_v1.provider_keys[0].data)) == jsonencode({ ANTHROPIC_API_KEY = "test-a", OPENAI_API_KEY = "test-o" })
    error_message = "provider keys must be in the Secret"
  }
  assert {
    condition     = nonsensitive(kubernetes_secret_v1.clients[0].data.tokens) == "t1,t2"
    error_message = "client tokens must be in the Secret"
  }
  assert {
    condition     = !strcontains(helm_release.this.values[0], "test-a") && !strcontains(helm_release.this.values[0], "t1,t2")
    error_message = "no secret may appear in Helm values"
  }
  assert {
    condition     = yamldecode(helm_release.this.values[0]).providerSecret.existingSecret == "llm-gateway-provider-keys"
    error_message = "chart must be pointed at the created Secret"
  }
}

run "a_drained_provider_needs_no_key" {
  command = plan

  variables {
    providers_config = {
      primary = { kind = "anthropic", base_url = "https://api.anthropic.com", api_key_env = "ANTHROPIC_API_KEY", drained = true }
      backup  = { kind = "openai", base_url = "https://api.openai.com/v1", api_key_env = "OPENAI_API_KEY" }
    }
    provider_api_keys = { OPENAI_API_KEY = "test-o" }
  }

  assert {
    condition     = sort(keys(nonsensitive(kubernetes_secret_v1.provider_keys[0].data))) == sort(["OPENAI_API_KEY"])
    error_message = "only undrained providers need keys"
  }
  assert {
    condition     = yamldecode(helm_release.this.values[0]).config.providers.primary.drained == true
    error_message = "drained must reach the gateway"
  }
}

run "a_missing_key_is_refused" {
  command = plan

  variables {
    provider_api_keys = { ANTHROPIC_API_KEY = "test-a" }
  }

  expect_failures = [kubernetes_secret_v1.provider_keys]
}

run "existing_secrets_are_used_as_they_are" {
  command = plan

  variables {
    provider_api_keys        = {}
    client_tokens            = []
    existing_provider_secret = "vault-synced-keys"
    existing_client_secret   = "vault-synced-clients"
  }

  assert {
    condition     = length(kubernetes_secret_v1.provider_keys) == 0 && length(kubernetes_secret_v1.clients) == 0
    error_message = "no Secret should be created"
  }
  assert {
    condition     = yamldecode(helm_release.this.values[0]).auth.existingSecret == "vault-synced-clients"
    error_message = "existing client Secret must be used"
  }
}

run "no_tokens_means_no_install_unless_opted_in" {
  command = plan

  variables {
    client_tokens = []
  }

  expect_failures = [helm_release.this]
}

run "opting_out_of_auth_is_explicit" {
  command = plan

  variables {
    client_tokens         = []
    allow_unauthenticated = true
  }

  assert {
    condition     = yamldecode(helm_release.this.values[0]).auth.enabled == false
    error_message = "auth must be off only when asked"
  }
}

run "routes_must_name_known_providers" {
  command = plan

  variables {
    routes = { default = { targets = [{ provider = "nope", model = "m" }] } }
  }

  expect_failures = [var.routes]
}

run "unknown_provider_kinds_are_refused" {
  command = plan

  variables {
    providers_config = { x = { kind = "bedrock", base_url = "https://x" } }
    routes           = { default = { targets = [{ provider = "x", model = "m" }] } }
  }

  expect_failures = [var.providers_config]
}

run "a_chart_from_a_repository_must_be_pinned" {
  command = plan

  variables {
    chart_repository = "oci://ghcr.io/avavaziri/charts"
  }

  expect_failures = [var.chart_version]
}

run "autoscaling_and_tracing_settings" {
  command = plan

  variables {
    autoscaling     = { max_replicas = 6 }
    otlp_endpoint   = "http://otel-collector.observability.svc.cluster.local:4318"
    capture_content = "SPAN_ONLY"
    environment     = "staging"
  }

  assert {
    condition     = yamldecode(helm_release.this.values[0]).autoscaling.maxReplicas == 6 && yamldecode(helm_release.this.values[0]).autoscaling.minReplicas == 2
    error_message = "autoscaling settings must reach the chart"
  }
  assert {
    condition     = yamldecode(helm_release.this.values[0]).telemetry.resourceAttributes["deployment.environment.name"] == "staging"
    error_message = "environment must be sent as a resource attribute"
  }
}
