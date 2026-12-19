variable "name" {
  description = "Helm release name. Also prefixes the Secrets this module creates."
  type        = string
  default     = "llm-gateway"

  validation {
    condition     = can(regex("^[a-z0-9]([-a-z0-9]{0,40}[a-z0-9])?$", var.name))
    error_message = "name must be a DNS label of at most 42 characters."
  }
}

variable "namespace" {
  description = "Namespace to install into."
  type        = string
}

variable "create_namespace" {
  description = "Create the namespace. Set false when it is managed elsewhere."
  type        = bool
  default     = true
}

variable "chart_path" {
  description = "Local path to the chart, used when chart_repository is null. Defaults to the chart in this repository."
  type        = string
  default     = null
}

variable "chart_repository" {
  description = "Helm repository URL or oci:// registry to install the chart from instead of a local path."
  type        = string
  default     = null
}

variable "chart_version" {
  description = "Chart version, required with chart_repository."
  type        = string
  default     = null

  validation {
    condition     = var.chart_repository == null || var.chart_version != null
    error_message = "Pin chart_version when installing from chart_repository."
  }
}

variable "image" {
  description = "Gateway image. tag null means the chart's appVersion."
  type = object({
    repository  = string
    tag         = optional(string)
    pull_policy = optional(string, "IfNotPresent")
  })
  default = {
    repository = "ghcr.io/avavaziri/llm-gateway"
  }
}

variable "replicas" {
  description = "Pod count when autoscaling is off."
  type        = number
  default     = 2

  validation {
    condition     = var.replicas >= 1 && floor(var.replicas) == var.replicas
    error_message = "replicas must be a whole number of at least 1."
  }
}

variable "providers_config" {
  description = <<-EOT
    LLM providers, keyed by the name routes use. kind is "anthropic" or "openai" (any
    OpenAI-compatible server). api_key_env names the environment variable that holds the
    key; supply the value in provider_api_keys or an existing Secret.
  EOT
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

  validation {
    condition     = length(var.providers_config) > 0
    error_message = "Define at least one provider."
  }
  validation {
    condition     = alltrue([for p in values(var.providers_config) : contains(["anthropic", "openai"], p.kind)])
    error_message = "Each provider kind must be \"anthropic\" or \"openai\"."
  }
  validation {
    condition     = alltrue([for p in values(var.providers_config) : can(regex("^https?://", p.base_url))])
    error_message = "Each provider base_url must start with http:// or https://."
  }
  validation {
    condition = alltrue([
      for p in values(var.providers_config) : p.api_key_env == null || can(regex("^[A-Z_][A-Z0-9_]*$", p.api_key_env))
    ])
    error_message = "api_key_env must be an environment variable name like ANTHROPIC_API_KEY."
  }
}

variable "routes" {
  description = "Routes: an ordered list of provider/model targets to try. The first is the primary."
  type = map(object({
    targets = list(object({
      provider = string
      model    = string
    }))
    attempts_per_target = optional(number)
  }))

  validation {
    condition     = length(var.routes) > 0 && alltrue([for r in values(var.routes) : length(r.targets) > 0])
    error_message = "Define at least one route, each with at least one target."
  }
  validation {
    condition = alltrue(flatten([
      for r in values(var.routes) : [for t in r.targets : contains(keys(var.providers_config), t.provider)]
    ]))
    error_message = "Every route target must name a provider defined in providers_config."
  }
}

variable "resilience" {
  description = "Overrides for the gateway's resilience settings, e.g. { breaker_open_seconds = 60 }."
  type        = map(number)
  default     = {}

  validation {
    condition = alltrue([for k in keys(var.resilience) : contains([
      "breaker_failure_threshold", "breaker_open_seconds", "retry_base_delay_seconds",
      "retry_max_delay_seconds", "retry_budget_ratio", "retry_budget_burst",
      "default_rate_limit_cooldown_seconds", "max_rate_limit_cooldown_seconds",
      "request_deadline_seconds",
    ], k)])
    error_message = "Unknown key in resilience."
  }
}

variable "provider_api_keys" {
  description = "API keys by environment variable name. Stored in a Secret this module creates (and in Terraform state: keep state encrypted). Leave empty to use existing_provider_secret."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "existing_provider_secret" {
  description = "Name of a Secret you manage (e.g. with External Secrets) holding the API keys. Used instead of provider_api_keys."
  type        = string
  default     = null
}

variable "client_tokens" {
  description = "Bearer tokens callers must send. Stored in a Secret this module creates."
  type        = list(string)
  default     = []
  sensitive   = true
}

variable "existing_client_secret" {
  description = "Name of a Secret you manage with a `tokens` key, instead of client_tokens."
  type        = string
  default     = null
}

variable "allow_unauthenticated" {
  description = "Run without client tokens. Only behind your own authentication."
  type        = bool
  default     = false
}

variable "otlp_endpoint" {
  description = "OTLP/HTTP endpoint for traces, e.g. the observability module's otlp_http_endpoint. null turns tracing off."
  type        = string
  default     = null
}

variable "capture_content" {
  description = "Record prompt text and model output in traces: NO_CONTENT, SPAN_ONLY or SPAN_AND_EVENT."
  type        = string
  default     = "NO_CONTENT"

  validation {
    condition     = contains(["NO_CONTENT", "SPAN_ONLY", "SPAN_AND_EVENT"], var.capture_content)
    error_message = "capture_content must be NO_CONTENT, SPAN_ONLY or SPAN_AND_EVENT."
  }
}

variable "environment" {
  description = "Environment name, sent as the deployment.environment.name trace attribute."
  type        = string
  default     = "dev"
}

variable "autoscaling" {
  description = "Horizontal pod autoscaling on CPU. null keeps a fixed replica count."
  type = object({
    min_replicas = optional(number, 2)
    max_replicas = optional(number, 10)
    target_cpu   = optional(number, 70)
  })
  default = null
}

variable "extra_values" {
  description = "Extra Helm values documents (YAML strings), merged last."
  type        = list(string)
  default     = []
}

variable "wait" {
  description = "Wait until the pods are ready."
  type        = bool
  default     = true
}

variable "timeout_seconds" {
  description = "How long Helm waits for the release."
  type        = number
  default     = 300
}
