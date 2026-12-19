# observability module

Runs an OpenTelemetry Collector that receives the gateway's traces and forwards them to
Langfuse, LangSmith, Braintrust or any other OTLP/HTTP backend, or several at once. The
gateway only knows the collector's address, so changing or adding a backend never touches it.

```text
gateway --OTLP--> collector --> Langfuse (self-hosted or cloud)
                     |-------> LangSmith / Braintrust / Tempo (optional)
```

```hcl
module "observability" {
  source = "github.com/Avavaziri/llm-gateway-platform//terraform/modules/observability?ref=v0.1.0"

  langfuse            = { base_url = module.langfuse.base_url, project_id = module.langfuse.project_id }
  langfuse_secret_key = module.langfuse.secret_key

  otlp_exporters        = { langsmith = { endpoint = "https://api.smith.langchain.com/otel" } }
  otlp_exporter_headers = { langsmith = { "x-api-key" = var.langsmith_key } }
}
```

What it does:

- Strips prompt text and model output (`gen_ai.input.messages`, `gen_ai.output.messages`,
  `gen_ai.system_instructions`) from every span before it leaves the cluster, unless you set
  `drop_message_content = false`. A gateway accidentally set to capture content still sends
  none.
- Sends to Langfuse's OTLP endpoint with its current headers: `Authorization: Bearer <sk>`,
  `langfuse-project-id` and `x-langfuse-ingestion-version: 4` (without that one Langfuse v4
  can take minutes to show a trace).
- Keeps every credential in a Secret, read by the collector as environment variables; the
  collector config only says `${env:...}`.
- Removes the chart's unused default receivers (Jaeger, Zipkin, Prometheus) and pipelines.

## Inputs

| Name | Default | What it is |
|---|---|---|
| `langfuse` / `langfuse_secret_key` | `null` | `{base_url, project_id}` and the project's secret key. |
| `otlp_exporters` / `otlp_exporter_headers` | `{}` | Other backends by name, and their auth headers. |
| `drop_message_content` | `true` | Strip prompt and output text from spans. |
| `debug_exporter` | `none` | `basic` or `detailed` also logs spans. |
| `name`, `namespace`, `create_namespace`, `chart_version`, `image`, `replicas`, `resources`, `wait` | | Release details. |

At least one destination is required.

## Outputs

`otlp_http_endpoint` (give it to the gateway), `otlp_grpc_endpoint`, `namespace`, `exporters`.
