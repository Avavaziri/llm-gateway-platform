# Unit tests against mocked providers. The e2e workflow applies this module for real.

mock_provider "helm" {}
mock_provider "kubernetes" {}

run "langfuse_and_langsmith_with_secrets_kept_out_of_config" {
  command = plan

  variables {
    langfuse            = { base_url = "http://langfuse-web.langfuse.svc.cluster.local:3000/", project_id = "proj-1" }
    langfuse_secret_key = "sk-lf-test"
    otlp_exporters      = { langsmith = { endpoint = "https://api.smith.langchain.com/otel" } }
    otlp_exporter_headers = {
      langsmith = { "x-api-key" = "ls-test" }
    }
  }

  assert {
    condition     = output.exporters == tolist(["otlp_http/langfuse", "otlp_http/langsmith"])
    error_message = "both destinations must be in the pipeline"
  }
  assert {
    condition     = yamldecode(helm_release.collector.values[0]).config.exporters["otlp_http/langfuse"].endpoint == "http://langfuse-web.langfuse.svc.cluster.local:3000/api/public/otel"
    error_message = "Langfuse OTLP path must be appended once"
  }
  assert {
    condition     = yamldecode(helm_release.collector.values[0]).config.exporters["otlp_http/langfuse"].headers.Authorization == "Bearer $${env:LANGFUSE_SECRET_KEY}"
    error_message = "the Langfuse key must come from the environment"
  }
  assert {
    condition     = yamldecode(helm_release.collector.values[0]).config.exporters["otlp_http/langsmith"].headers["x-api-key"] == "$${env:OTLP_HEADER_LANGSMITH_X_API_KEY}"
    error_message = "LangSmith header must come from the environment"
  }
  assert {
    condition     = !strcontains(helm_release.collector.values[0], "sk-lf-test") && !strcontains(helm_release.collector.values[0], "ls-test")
    error_message = "no secret may appear in Helm values"
  }
  assert {
    condition     = jsonencode(nonsensitive(kubernetes_secret_v1.exporter_auth[0].data)) == jsonencode({ LANGFUSE_SECRET_KEY = "sk-lf-test", OTLP_HEADER_LANGSMITH_X_API_KEY = "ls-test" })
    error_message = "secrets must be in the Secret"
  }
}

run "content_is_dropped_by_default" {
  command = plan

  variables {
    debug_exporter = "basic"
  }

  assert {
    condition     = yamldecode(helm_release.collector.values[0]).config.service.pipelines.traces.processors == ["memory_limiter", "attributes/drop_content", "batch"]
    error_message = "the redaction processor must sit between the limiter and the batcher"
  }
  assert {
    condition     = contains([for a in yamldecode(helm_release.collector.values[0]).config.processors["attributes/drop_content"].actions : a.key], "gen_ai.input.messages")
    error_message = "prompt text must be dropped"
  }
  assert {
    condition     = length(kubernetes_secret_v1.exporter_auth) == 0
    error_message = "no Secret is needed without credentials"
  }
}

run "content_can_be_kept_on_purpose" {
  command = plan

  variables {
    debug_exporter       = "basic"
    drop_message_content = false
  }

  assert {
    condition     = yamldecode(helm_release.collector.values[0]).config.service.pipelines.traces.processors == ["memory_limiter", "batch"]
    error_message = "no redaction when switched off"
  }
}

run "unused_default_pipelines_are_removed" {
  command = plan

  variables {
    debug_exporter = "detailed"
  }

  assert {
    condition     = yamldecode(helm_release.collector.values[0]).config.service.pipelines.metrics == null && yamldecode(helm_release.collector.values[0]).config.receivers.jaeger == null
    error_message = "the chart's default metrics pipeline and jaeger receiver must be removed"
  }
  assert {
    condition     = output.otlp_http_endpoint == "http://otel-collector.observability.svc.cluster.local:4318"
    error_message = "unexpected endpoint"
  }
}

run "a_pipeline_needs_a_destination" {
  command         = plan
  expect_failures = [helm_release.collector]
}

run "langfuse_needs_its_key" {
  command = plan

  variables {
    langfuse = { base_url = "https://cloud.langfuse.com", project_id = "p" }
  }

  expect_failures = [kubernetes_secret_v1.exporter_auth]
}

run "headers_for_an_unknown_exporter_are_refused" {
  command = plan

  variables {
    debug_exporter        = "basic"
    otlp_exporter_headers = { braintrust = { Authorization = "Bearer x" } }
  }

  expect_failures = [helm_release.collector]
}
