locals {
  chart = var.chart_repository == null ? coalesce(var.chart_path, "${path.module}/../../../charts/llm-gateway") : "llm-gateway"

  # Drop unset optional attributes: the gateway rejects keys it does not know, and null
  # is not a valid value for most of them.
  providers = {
    for name, p in var.providers_config : name => { for k, v in p : k => v if v != null }
  }
  routes = {
    for name, r in var.routes : name => { for k, v in r : k => v if v != null }
  }

  key_envs        = toset(compact([for p in values(var.providers_config) : p.api_key_env if !p.drained]))
  manage_keys     = var.existing_provider_secret == null && length(local.key_envs) > 0
  provider_secret = var.existing_provider_secret != null ? var.existing_provider_secret : (local.manage_keys ? "${var.name}-provider-keys" : "")

  manage_clients = var.existing_client_secret == null && nonsensitive(length(var.client_tokens)) > 0
  auth_enabled   = !var.allow_unauthenticated
  client_secret  = var.existing_client_secret != null ? var.existing_client_secret : (local.manage_clients ? "${var.name}-clients" : "")

  values = {
    image = merge(
      { repository = var.image.repository, pullPolicy = var.image.pull_policy },
      var.image.tag == null ? {} : { tag = var.image.tag },
    )
    fullnameOverride = var.name
    replicaCount     = var.replicas
    config = merge(
      { providers = local.providers, routes = local.routes },
      length(var.resilience) == 0 ? {} : { resilience = var.resilience },
    )
    providerSecret = { existingSecret = local.provider_secret }
    auth           = { enabled = local.auth_enabled, existingSecret = local.client_secret }
    telemetry = {
      otlpEndpoint       = var.otlp_endpoint == null ? "" : var.otlp_endpoint
      captureContent     = var.capture_content
      resourceAttributes = { "deployment.environment.name" = var.environment }
    }
    autoscaling = merge({ enabled = var.autoscaling != null }, var.autoscaling == null ? {} : {
      minReplicas                    = var.autoscaling.min_replicas
      maxReplicas                    = var.autoscaling.max_replicas
      targetCPUUtilizationPercentage = var.autoscaling.target_cpu
    })
  }
}

resource "kubernetes_namespace_v1" "this" {
  count = var.create_namespace ? 1 : 0

  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of" = "llm-gateway-platform"
    }
  }
}

resource "kubernetes_secret_v1" "provider_keys" {
  count = local.manage_keys ? 1 : 0

  metadata {
    name      = local.provider_secret
    namespace = var.namespace
  }
  data = { for env in local.key_envs : env => var.provider_api_keys[env] }

  lifecycle {
    precondition {
      condition     = alltrue([for env in local.key_envs : contains(keys(var.provider_api_keys), env)])
      error_message = "provider_api_keys must hold a value for every api_key_env of a provider that is not drained (or set existing_provider_secret)."
    }
  }

  depends_on = [kubernetes_namespace_v1.this]
}

resource "kubernetes_secret_v1" "clients" {
  count = local.manage_clients ? 1 : 0

  metadata {
    name      = local.client_secret
    namespace = var.namespace
  }
  data = { tokens = join(",", var.client_tokens) }

  depends_on = [kubernetes_namespace_v1.this]
}

resource "helm_release" "this" {
  name       = var.name
  namespace  = var.namespace
  chart      = local.chart
  repository = var.chart_repository
  version    = var.chart_version

  values  = concat([yamlencode(local.values)], var.extra_values)
  wait    = var.wait
  timeout = var.timeout_seconds
  atomic  = true

  lifecycle {
    precondition {
      condition     = var.allow_unauthenticated || local.client_secret != ""
      error_message = "Give client_tokens or existing_client_secret, or set allow_unauthenticated = true behind your own auth."
    }
  }

  depends_on = [
    kubernetes_namespace_v1.this,
    kubernetes_secret_v1.provider_keys,
    kubernetes_secret_v1.clients,
  ]
}
