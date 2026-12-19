locals {
  # Header names are not secret; their values are.
  header_names = nonsensitive({ for e, hs in var.otlp_exporter_headers : e => keys(hs) })
  header_envs = merge({}, [
    for e, names in local.header_names : {
      for h in names : "OTLP_HEADER_${upper(replace("${e}_${h}", "/[^a-zA-Z0-9]/", "_"))}" => {
        exporter = e
        header   = h
      }
    }
  ]...)
  use_langfuse = var.langfuse != null
  secret_name  = "${var.name}-exporter-auth"
  need_secret  = local.use_langfuse || length(local.header_envs) > 0

  langfuse_exporter = local.use_langfuse ? {
    "otlp_http/langfuse" = {
      endpoint = "${trimsuffix(var.langfuse.base_url, "/")}/api/public/otel"
      headers = {
        Authorization                  = "Bearer $${env:LANGFUSE_SECRET_KEY}"
        "langfuse-project-id"          = var.langfuse.project_id
        "x-langfuse-ingestion-version" = "4"
      }
    }
  } : {}

  other_exporters = {
    for name, exp in var.otlp_exporters : "otlp_http/${name}" => merge(
      { endpoint = exp.endpoint },
      length(lookup(local.header_names, name, [])) == 0 ? {} : {
        headers = {
          for env, h in local.header_envs : h.header => "$${env:${env}}" if h.exporter == name
        }
      },
    )
  }

  debug_exporter = var.debug_exporter == "none" ? {} : { debug = { verbosity = var.debug_exporter } }
  exporters      = merge(local.langfuse_exporter, local.other_exporters, local.debug_exporter)

  content_keys = [
    "gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.system_instructions",
    "langfuse.observation.input", "langfuse.observation.output",
  ]
  redact = var.drop_message_content ? {
    "attributes/drop_content" = {
      actions = [for key in local.content_keys : { key = key, action = "delete" }]
    }
  } : {}

  values = {
    mode             = "deployment"
    fullnameOverride = var.name
    replicaCount     = var.replicas
    image = merge(
      { repository = var.image.repository },
      var.image.tag == null ? {} : { tag = var.image.tag },
    )
    resources = var.resources
    ports = {
      "jaeger-compact" = { enabled = false }
      "jaeger-thrift"  = { enabled = false }
      "jaeger-grpc"    = { enabled = false }
      zipkin           = { enabled = false }
    }
    extraEnvs = concat(
      local.use_langfuse ? [{
        name      = "LANGFUSE_SECRET_KEY"
        valueFrom = { secretKeyRef = { name = local.secret_name, key = "LANGFUSE_SECRET_KEY" } }
      }] : [],
      [for env in sort(keys(local.header_envs)) : {
        name      = env
        valueFrom = { secretKeyRef = { name = local.secret_name, key = env } }
      }],
    )
    config = {
      # null removes the chart's default receivers and pipelines we do not use.
      receivers  = { jaeger = null, zipkin = null, prometheus = null }
      processors = local.redact
      exporters  = merge({ debug = null }, local.exporters)
      service = {
        pipelines = {
          logs    = null
          metrics = null
          traces = {
            receivers  = ["otlp"]
            processors = concat(["memory_limiter"], keys(local.redact), ["batch"])
            exporters  = sort(keys(local.exporters))
          }
        }
      }
    }
  }
}

resource "kubernetes_namespace_v1" "this" {
  count = var.create_namespace ? 1 : 0

  metadata {
    name   = var.namespace
    labels = { "app.kubernetes.io/part-of" = "llm-gateway-platform" }
  }
}

resource "kubernetes_secret_v1" "exporter_auth" {
  count = local.need_secret ? 1 : 0

  metadata {
    name      = local.secret_name
    namespace = var.namespace
  }
  data = merge(
    local.use_langfuse ? { LANGFUSE_SECRET_KEY = var.langfuse_secret_key } : {},
    { for env, h in local.header_envs : env => var.otlp_exporter_headers[h.exporter][h.header] },
  )

  lifecycle {
    precondition {
      condition     = !local.use_langfuse || var.langfuse_secret_key != null
      error_message = "langfuse is set but langfuse_secret_key is empty."
    }
  }

  depends_on = [kubernetes_namespace_v1.this]
}

resource "helm_release" "collector" {
  name       = var.name
  namespace  = var.namespace
  repository = "https://open-telemetry.github.io/opentelemetry-helm-charts"
  chart      = "opentelemetry-collector"
  version    = var.chart_version

  values  = [yamlencode(local.values)]
  wait    = var.wait
  timeout = 300
  atomic  = true

  lifecycle {
    precondition {
      condition     = length(local.exporters) > 0
      error_message = "Configure at least one destination: langfuse, otlp_exporters or debug_exporter."
    }
    precondition {
      condition     = alltrue([for e in keys(local.header_names) : contains(keys(var.otlp_exporters), e)])
      error_message = "otlp_exporter_headers names an exporter that is not in otlp_exporters."
    }
  }

  depends_on = [kubernetes_namespace_v1.this, kubernetes_secret_v1.exporter_auth]
}
