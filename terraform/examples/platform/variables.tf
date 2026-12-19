variable "kubeconfig_path" {
  description = "kubeconfig to use."
  type        = string
  default     = "~/.kube/config"
}

variable "kube_context" {
  description = "kubeconfig context. null uses the current one."
  type        = string
  default     = null
}

variable "environment" {
  description = "Environment name on traces."
  type        = string
  default     = "dev"
}

variable "gateway_namespace" {
  description = "Namespace for the gateway."
  type        = string
  default     = "llm-gateway"
}

variable "gateway_image" {
  description = "Gateway image."
  type = object({
    repository  = string
    tag         = optional(string)
    pull_policy = optional(string, "IfNotPresent")
  })
  default = { repository = "ghcr.io/avavaziri/llm-gateway" }
}

variable "gateway_replicas" {
  description = "Gateway pods."
  type        = number
  default     = 2
}

variable "providers_config" {
  description = "LLM providers; see the llm-gateway module."
  type = map(object({
    kind             = string
    base_url         = string
    api_key_env      = optional(string)
    auth_header      = optional(string)
    max_tokens_field = optional(string)
    api_version      = optional(string)
    timeout_seconds  = optional(number)
    max_concurrency  = optional(number)
    drained          = optional(bool, false)
  }))
}

variable "routes" {
  description = "Routes; see the llm-gateway module."
  type = map(object({
    targets = list(object({
      provider = string
      model    = string
    }))
    attempts_per_target = optional(number)
  }))
}

variable "resilience" {
  description = "Resilience overrides; see the llm-gateway module."
  type        = map(number)
  default     = {}
}

variable "provider_api_keys" {
  description = "API keys by environment variable name. Pass them with TF_VAR_provider_api_keys, never in a committed file."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "client_tokens" {
  description = "Bearer tokens callers use. Pass them with TF_VAR_client_tokens."
  type        = list(string)
  sensitive   = true
}

variable "enable_langfuse" {
  description = "Install self-hosted Langfuse and send traces to it."
  type        = bool
  default     = true
}

variable "langfuse_size" {
  description = "small or production; see the langfuse module."
  type        = string
  default     = "small"
}

variable "otlp_exporters" {
  description = "Other trace backends (LangSmith, Braintrust, Grafana Tempo...); see the observability module."
  type = map(object({
    endpoint = string
  }))
  default = {}
}

variable "otlp_exporter_headers" {
  description = "Auth headers for otlp_exporters."
  type        = map(map(string))
  default     = {}
  sensitive   = true
}

variable "debug_exporter" {
  description = "Also log spans in the collector: none, basic or detailed."
  type        = string
  default     = "none"

  validation {
    condition     = contains(["none", "basic", "detailed"], var.debug_exporter)
    error_message = "debug_exporter must be none, basic or detailed."
  }
}
