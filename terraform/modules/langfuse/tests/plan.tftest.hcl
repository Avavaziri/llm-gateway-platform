# Unit tests against mocked providers. The e2e-langfuse workflow job applies it for real.

mock_provider "helm" {}
mock_provider "kubernetes" {}
mock_provider "random" {}

run "keys_are_generated_and_kept_out_of_values" {
  command = apply

  assert {
    condition     = startswith(nonsensitive(output.public_key), "pk-lf-") && startswith(nonsensitive(output.secret_key), "sk-lf-")
    error_message = "keys must use Langfuse's prefixes"
  }
  assert {
    condition     = alltrue([for v in helm_release.langfuse.values : !strcontains(v, nonsensitive(output.secret_key))])
    error_message = "the secret key must not be in Helm values"
  }
  assert {
    condition     = length(yamldecode(helm_release.langfuse.values[1]).langfuse.additionalEnv) == 9
    error_message = "every init setting must reach the pods from the Secret"
  }
  assert {
    condition     = output.otlp_endpoint == "http://langfuse-web.langfuse.svc.cluster.local:3000/api/public/otel"
    error_message = "unexpected OTLP endpoint"
  }
}

run "small_is_the_default_and_telemetry_is_off" {
  command = plan

  assert {
    condition     = yamldecode(helm_release.langfuse.values[0]).clickhouse.keeper.replicas == 1
    error_message = "small must run one Keeper"
  }
  assert {
    condition     = yamldecode(helm_release.langfuse.values[0]).s3.master.volumeSizeLimitMB == 100
    error_message = "small storage must not reserve 1 GB pieces"
  }
  assert {
    condition     = yamldecode(helm_release.langfuse.values[1]).langfuse.nextauth.url == "http://localhost:3000"
    error_message = "without public_url, sign-in must work through a port-forward"
  }
  assert {
    condition     = yamldecode(helm_release.langfuse.values[1]).langfuse.features.telemetryEnabled == false
    error_message = "usage statistics must be off unless asked"
  }
  assert {
    condition     = length(helm_release.cert_manager) == 1 && length(helm_release.clickhouse_operator) == 1
    error_message = "prerequisites are installed by default"
  }
}

run "production_uses_the_chart_sizing" {
  command = plan

  variables {
    size                        = "production"
    install_cert_manager        = false
    install_clickhouse_operator = false
    public_url                  = "https://langfuse.example.com"
  }

  assert {
    condition     = length(helm_release.langfuse.values) == 1
    error_message = "production must not add the small sizing"
  }
  assert {
    condition     = yamldecode(helm_release.langfuse.values[0]).langfuse.nextauth.url == "https://langfuse.example.com"
    error_message = "public_url must be used for sign-in links"
  }
  assert {
    condition     = length(helm_release.cert_manager) == 0 && length(helm_release.clickhouse_operator) == 0
    error_message = "prerequisites must be skippable"
  }
}

run "bad_project_ids_are_refused" {
  command = plan

  variables {
    project = { id = "Has Spaces" }
  }

  expect_failures = [var.project]
}
