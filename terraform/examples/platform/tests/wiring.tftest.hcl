# Checks the modules are wired together correctly, with mocked providers.
# The e2e workflow applies this same root to a real kind cluster.

mock_provider "helm" {}
mock_provider "kubernetes" {}
mock_provider "random" {}

variables {
  providers_config = {
    primary = { kind = "anthropic", base_url = "http://fake-primary.llm-fakes.svc", api_key_env = "PRIMARY_KEY" }
  }
  routes            = { default = { targets = [{ provider = "primary", model = "m" }] } }
  provider_api_keys = { PRIMARY_KEY = "k" }
  client_tokens     = ["t"]
}

run "langfuse_receives_the_traces" {
  command = apply

  assert {
    condition     = output.trace_destinations == tolist(["otlp_http/langfuse"])
    error_message = "traces must go to Langfuse"
  }
  assert {
    condition     = yamldecode(module.gateway.helm_values).telemetry.otlpEndpoint == "http://otel-collector.observability.svc.cluster.local:4318"
    error_message = "the gateway must send traces to the collector"
  }
}

run "without_langfuse_traces_are_logged" {
  command = plan

  variables {
    enable_langfuse = false
  }

  assert {
    condition     = output.trace_destinations == tolist(["debug"])
    error_message = "with no backend the collector must log spans"
  }
  assert {
    condition     = output.langfuse_url == null
    error_message = "no Langfuse address without Langfuse"
  }
}

run "ci_can_log_spans_in_detail" {
  command = plan

  variables {
    enable_langfuse = false
    debug_exporter  = "detailed"
  }

  assert {
    condition     = yamldecode(module.observability.helm_values).config.exporters.debug.verbosity == "detailed"
    error_message = "the chosen debug detail must be used"
  }
}
