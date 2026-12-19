output "base_url" {
  description = "In-cluster address of Langfuse. Pass it to the observability module."
  value       = local.base_url
  depends_on  = [helm_release.langfuse]
}

output "otlp_endpoint" {
  description = "Langfuse's OTLP/HTTP endpoint."
  value       = "${local.base_url}/api/public/otel"
  depends_on  = [helm_release.langfuse]
}

output "project_id" {
  description = "Project created on first start."
  value       = var.project.id
}

output "public_key" {
  description = "Project public key (pk-lf-...)."
  value       = kubernetes_secret_v1.init.data["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"]
  sensitive   = true
}

output "secret_key" {
  description = "Project secret key (sk-lf-...). Send traces with it."
  value       = kubernetes_secret_v1.init.data["LANGFUSE_INIT_PROJECT_SECRET_KEY"]
  sensitive   = true
}

output "admin_email" {
  description = "Admin sign-in email."
  value       = var.admin_email
}

output "admin_password" {
  description = "Admin sign-in password."
  value       = random_password.admin.result
  sensitive   = true
}

output "namespace" {
  description = "Namespace Langfuse runs in."
  value       = helm_release.langfuse.namespace
}
