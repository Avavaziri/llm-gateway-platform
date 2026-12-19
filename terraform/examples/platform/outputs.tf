output "gateway_url" {
  description = "In-cluster gateway address. From a laptop: kubectl -n <namespace> port-forward svc/llm-gateway 8080:80."
  value       = module.gateway.service_url
}

output "gateway_namespace" {
  description = "Gateway namespace."
  value       = module.gateway.namespace
}

output "routes" {
  description = "Routes callers can use."
  value       = module.gateway.routes
}

output "trace_destinations" {
  description = "Where the collector sends traces."
  value       = module.observability.exporters
}

output "langfuse_url" {
  description = "In-cluster Langfuse address. From a laptop: kubectl -n langfuse port-forward svc/langfuse-web 3000:3000."
  value       = var.enable_langfuse ? module.langfuse[0].base_url : null
}

output "langfuse_admin_email" {
  description = "Langfuse sign-in email."
  value       = var.enable_langfuse ? module.langfuse[0].admin_email : null
}

output "langfuse_admin_password" {
  description = "Langfuse sign-in password: terraform output -raw langfuse_admin_password."
  value       = var.enable_langfuse ? module.langfuse[0].admin_password : null
  sensitive   = true
}

output "langfuse_public_key" {
  description = "Langfuse project public key, for reading traces back through its API."
  value       = var.enable_langfuse ? module.langfuse[0].public_key : null
  sensitive   = true
}

output "langfuse_secret_key" {
  description = "Langfuse project secret key."
  value       = var.enable_langfuse ? module.langfuse[0].secret_key : null
  sensitive   = true
}
