variable "name" {
  description = "Helm release name, also the collector's Service name."
  type        = string
  default     = "otel-collector"
}

variable "namespace" {
  description = "Namespace for the collector."
  type        = string
  default     = "observability"
}

variable "create_namespace" {
  description = "Create the namespace."
  type        = bool
  default     = true
}

variable "chart_version" {
  description = "opentelemetry-collector chart version."
  type        = string
  default     = "0.185.0"
}

variable "image" {
  description = "Collector image. The contrib build is needed for the attributes processor."
  type = object({
    repository = optional(string, "otel/opentelemetry-collector-contrib")
    tag        = optional(string)
  })
  default = {}
}

variable "replicas" {
  description = "Collector pods."
  type        = number
  default     = 1
}

variable "resources" {
  description = "Collector container resources."
  type        = any
  default = {
    requests = { cpu = "100m", memory = "128Mi" }
    limits   = { memory = "512Mi" }
  }
}

variable "langfuse" {
  description = <<-EOT
    Send traces to Langfuse (self-hosted or cloud). base_url is Langfuse's address, for
    example the langfuse module's base_url or https://cloud.langfuse.com. The secret key
    goes in langfuse_secret_key.
  EOT
  type = object({
    base_url   = string
    project_id = string
  })
  default = null
}

variable "langfuse_secret_key" {
  description = "Langfuse project secret key (sk-lf-...)."
  type        = string
  default     = null
  sensitive   = true
}

variable "otlp_exporters" {
  description = "Other OTLP/HTTP backends by name, e.g. { langsmith = { endpoint = \"https://api.smith.langchain.com/otel\" } }."
  type = map(object({
    endpoint = string
  }))
  default = {}

  validation {
    condition     = alltrue([for k in keys(var.otlp_exporters) : can(regex("^[a-z][a-z0-9_]*$", k))])
    error_message = "Exporter names must be lowercase letters, digits and underscores."
  }
}

variable "otlp_exporter_headers" {
  description = "Headers per entry in otlp_exporters, e.g. { langsmith = { x-api-key = \"...\" } }. Kept in a Secret and passed as environment variables, never written into the collector config."
  type        = map(map(string))
  default     = {}
  sensitive   = true
}

variable "drop_message_content" {
  description = "Strip prompt text and model output from spans before they leave the cluster, even if a gateway was set to capture them."
  type        = bool
  default     = true
}

variable "debug_exporter" {
  description = "Also log spans to the collector's own log: none, basic or detailed. Useful in tests."
  type        = string
  default     = "none"

  validation {
    condition     = contains(["none", "basic", "detailed"], var.debug_exporter)
    error_message = "debug_exporter must be none, basic or detailed."
  }
}

variable "wait" {
  description = "Wait until the collector is ready."
  type        = bool
  default     = true
}
