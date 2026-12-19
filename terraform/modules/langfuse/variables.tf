variable "name" {
  description = "Helm release name. Langfuse's web Service is <name>-web."
  type        = string
  default     = "langfuse"
}

variable "namespace" {
  description = "Namespace for Langfuse and its stores."
  type        = string
  default     = "langfuse"
}

variable "create_namespace" {
  description = "Create the namespace."
  type        = bool
  default     = true
}

variable "chart_version" {
  description = "langfuse chart version (2.x installs Langfuse v4)."
  type        = string
  default     = "2.4.1"
}

variable "install_cert_manager" {
  description = "Install cert-manager, which the ClickHouse operator needs. Set false if the cluster already has it."
  type        = bool
  default     = true
}

variable "cert_manager_version" {
  description = "cert-manager chart version."
  type        = string
  default     = "v1.20.2"
}

variable "install_clickhouse_operator" {
  description = "Install the ClickHouse operator, which runs Langfuse's ClickHouse. Set false if the cluster already has it."
  type        = bool
  default     = true
}

variable "clickhouse_operator_version" {
  description = "ClickHouse operator chart version."
  type        = string
  default     = "0.0.9"
}

variable "size" {
  description = "small: one replica of each store and small disks, for trying it out and CI. production: the chart's own sizing (three Keeper replicas, 100Gi ClickHouse disk)."
  type        = string
  default     = "small"

  validation {
    condition     = contains(["small", "production"], var.size)
    error_message = "size must be small or production."
  }
}

variable "public_url" {
  description = "Address people open Langfuse at. null means http://localhost:3000, through kubectl -n <namespace> port-forward svc/<name>-web 3000:3000."
  type        = string
  default     = null
}

variable "organization" {
  description = "Organization created on first start."
  type = object({
    id   = optional(string, "llm-platform")
    name = optional(string, "LLM platform")
  })
  default = {}
}

variable "project" {
  description = "Project created on first start. Its API keys are generated and returned as outputs."
  type = object({
    id   = optional(string, "llm-gateway")
    name = optional(string, "LLM gateway")
  })
  default = {}

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,62}$", var.project.id))
    error_message = "project.id must be 3-63 lowercase letters, digits and hyphens."
  }
}

variable "admin_email" {
  description = "Sign-in email for the first admin user. The password is generated (output admin_password)."
  type        = string
  default     = "admin@example.com"
}

variable "telemetry_enabled" {
  description = "Let Langfuse send anonymous usage statistics to its makers."
  type        = bool
  default     = false
}

variable "extra_values" {
  description = "Extra Helm values documents (YAML strings) for the langfuse chart, merged last, e.g. ingress or external stores."
  type        = list(string)
  default     = []
}

variable "timeout_seconds" {
  description = "How long Helm waits for Langfuse to be ready. ClickHouse and the migrations take a few minutes on first install."
  type        = number
  default     = 900
}
