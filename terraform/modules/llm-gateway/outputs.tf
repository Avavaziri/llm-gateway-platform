output "namespace" {
  description = "Namespace the gateway runs in."
  value       = helm_release.this.namespace
}

output "release_name" {
  description = "Helm release name."
  value       = helm_release.this.name
}

output "service_name" {
  description = "Kubernetes Service in front of the gateway."
  value       = var.name
}

output "service_url" {
  description = "In-cluster URL of the gateway."
  value       = "http://${var.name}.${var.namespace}.svc.cluster.local"
}

output "chart_version" {
  description = "Chart version Helm installed."
  value       = helm_release.this.metadata.version
}

output "provider_secret_name" {
  description = "Secret holding provider API keys (empty when no provider needs one)."
  value       = local.provider_secret
}

output "client_secret_name" {
  description = "Secret holding client bearer tokens."
  value       = local.client_secret
}

output "routes" {
  description = "Route names callers can use."
  value       = sort(keys(var.routes))
}

output "helm_values" {
  description = "The values this module gave the chart (no secrets: those stay in Secrets)."
  value       = yamlencode(local.values)
}
