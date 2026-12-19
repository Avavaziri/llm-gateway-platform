output "otlp_http_endpoint" {
  description = "Where gateways send traces (OTLP/HTTP). Pass it to the llm-gateway module's otlp_endpoint."
  value       = "http://${var.name}.${var.namespace}.svc.cluster.local:4318"
}

output "otlp_grpc_endpoint" {
  description = "OTLP/gRPC endpoint for other services."
  value       = "http://${var.name}.${var.namespace}.svc.cluster.local:4317"
}

output "namespace" {
  description = "Namespace of the collector."
  value       = helm_release.collector.namespace
}

output "exporters" {
  description = "Destinations the trace pipeline sends to."
  value       = sort(keys(local.exporters))
}

output "helm_values" {
  description = "The values this module gave the collector chart (credentials stay in a Secret)."
  value       = yamlencode(local.values)
}
