# Copy to real-providers.tfvars (git ignores *.tfvars) and pass the secrets as environment
# variables, never in the file:
#   export TF_VAR_provider_api_keys='{"ANTHROPIC_API_KEY":"...","OPENAI_API_KEY":"..."}'
#   export TF_VAR_client_tokens='["a-long-random-token"]'
#   terraform apply -var-file=real-providers.tfvars

environment = "prod"

gateway_image = {
  repository = "ghcr.io/avavaziri/llm-gateway"
  tag        = "0.1.0"
}

providers_config = {
  anthropic = {
    kind            = "anthropic"
    base_url        = "https://api.anthropic.com"
    api_key_env     = "ANTHROPIC_API_KEY"
    max_concurrency = 64
  }
  openai = {
    kind            = "openai"
    base_url        = "https://api.openai.com/v1"
    api_key_env     = "OPENAI_API_KEY"
    max_concurrency = 64
  }
}

routes = {
  default = {
    targets = [
      { provider = "anthropic", model = "claude-sonnet-5-5" },
      { provider = "openai", model = "gpt-5-mini" },
    ]
  }
  fast = {
    targets = [
      { provider = "anthropic", model = "claude-haiku-5-5" },
      { provider = "openai", model = "gpt-5-mini" },
    ]
  }
}

langfuse_size = "production"

# Send a copy of every trace to LangSmith as well (key via TF_VAR_otlp_exporter_headers):
# otlp_exporters = { langsmith = { endpoint = "https://api.smith.langchain.com/otel" } }
