# Applied after kind.tfvars in CI to rehearse the playbook's drain step.
providers_config = {
  primary = {
    kind            = "anthropic"
    base_url        = "http://fake-primary.llm-fakes.svc"
    api_key_env     = "PRIMARY_KEY"
    timeout_seconds = 2
    drained         = true
  }
  secondary = {
    kind             = "openai"
    base_url         = "http://fake-secondary.llm-fakes.svc/v1"
    api_key_env      = "SECONDARY_KEY"
    max_tokens_field = "max_tokens"
  }
}
