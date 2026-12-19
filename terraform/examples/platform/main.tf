# The whole platform on any Kubernetes cluster: gateway, trace collector and, optionally,
# self-hosted Langfuse. CI applies this root to a kind cluster on every pull request.

terraform {
  required_version = ">= 1.9"

  required_providers {
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.3"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 3.6"
    }
  }
}

provider "kubernetes" {
  config_path    = var.kubeconfig_path
  config_context = var.kube_context
}

provider "helm" {
  kubernetes = {
    config_path    = var.kubeconfig_path
    config_context = var.kube_context
  }
}

module "langfuse" {
  source = "../../modules/langfuse"
  count  = var.enable_langfuse ? 1 : 0

  size = var.langfuse_size
}

module "observability" {
  source = "../../modules/observability"

  langfuse = var.enable_langfuse ? {
    base_url   = module.langfuse[0].base_url
    project_id = module.langfuse[0].project_id
  } : null
  langfuse_secret_key   = var.enable_langfuse ? module.langfuse[0].secret_key : null
  otlp_exporters        = var.otlp_exporters
  otlp_exporter_headers = var.otlp_exporter_headers
  # With nowhere else to send traces, log them so they are still visible.
  debug_exporter = var.debug_exporter != "none" || var.enable_langfuse || length(var.otlp_exporters) > 0 ? var.debug_exporter : "basic"
}

module "gateway" {
  source = "../../modules/llm-gateway"

  namespace         = var.gateway_namespace
  image             = var.gateway_image
  replicas          = var.gateway_replicas
  providers_config  = var.providers_config
  routes            = var.routes
  resilience        = var.resilience
  provider_api_keys = var.provider_api_keys
  client_tokens     = var.client_tokens
  otlp_endpoint     = module.observability.otlp_http_endpoint
  environment       = var.environment
}
