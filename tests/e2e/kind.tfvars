# terraform/examples/platform on a kind cluster, pointed at the fake providers in fakes.yaml.
# CI passes the keys and token as TF_VAR_* environment variables.
environment      = "ci"
gateway_replicas = 2
gateway_image = {
  repository  = "llm-gateway"
  tag         = "e2e"
  pull_policy = "Never"
}

providers_config = {
  primary = {
    kind            = "anthropic"
    base_url        = "http://fake-primary.llm-fakes.svc"
    api_key_env     = "PRIMARY_KEY"
    timeout_seconds = 2
  }
  secondary = {
    kind             = "openai"
    base_url         = "http://fake-secondary.llm-fakes.svc/v1"
    api_key_env      = "SECONDARY_KEY"
    max_tokens_field = "max_tokens"
  }
}

routes = {
  default = {
    targets = [
      { provider = "primary", model = "claude-sonnet-5-5" },
      { provider = "secondary", model = "gpt-5-mini" },
    ]
  }
  fast = {
    targets = [{ provider = "secondary", model = "gpt-5-mini" }]
  }
}

# Short enough for the tests to watch a circuit open and close again.
resilience = {
  breaker_failure_threshold = 3
  breaker_open_seconds      = 10
}

enable_langfuse = false
debug_exporter  = "detailed"
