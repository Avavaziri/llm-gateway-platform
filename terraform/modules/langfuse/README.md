# langfuse module

Self-hosted [Langfuse](https://langfuse.com) v4 on any Kubernetes cluster, with a project and
API keys created on first start, so traces can flow without anyone clicking through a setup
screen.

```hcl
module "langfuse" {
  source = "github.com/Avavaziri/llm-gateway-platform//terraform/modules/langfuse?ref=v0.1.0"

  size       = "production"
  public_url = "https://langfuse.example.com"
}
```

What it installs:

1. cert-manager and the ClickHouse operator, which the Langfuse chart needs first. Turn them off
   with `install_cert_manager = false` / `install_clickhouse_operator = false` if your cluster
   already has them.
2. The official `langfuse` chart (Postgres, ClickHouse, Valkey and SeaweedFS for S3 storage,
   all in the cluster).
3. A Secret with the first organization, project, API keys and admin user. Langfuse reads it
   at start-up; the keys are random and come back as sensitive outputs.

`size = "small"` (default) runs one replica of each store on small disks: enough to try it
and for CI. `production` keeps the chart's own sizing (three ClickHouse Keeper replicas,
100Gi ClickHouse disk). For real use, also consider managed Postgres, ClickHouse and S3
through `extra_values` (see the chart's `examples/external-components`).

Usage statistics to Langfuse's makers are off unless `telemetry_enabled = true`. Public
sign-up is off: the admin user signs in with `admin_email` and `admin_password`.

## Inputs

| Name | Default | What it is |
|---|---|---|
| `size` | `small` | `small` or `production`. |
| `public_url` | `null` | Address people open Langfuse at. |
| `organization` / `project` | `llm-platform` / `llm-gateway` | `{id, name}` created on first start. |
| `admin_email` | `admin@example.com` | First user's sign-in. |
| `install_cert_manager`, `install_clickhouse_operator` | `true` | Install the prerequisites. |
| `chart_version`, `cert_manager_version`, `clickhouse_operator_version` | pinned | Versions. |
| `telemetry_enabled` | `false` | Anonymous usage statistics. |
| `name`, `namespace`, `create_namespace`, `extra_values`, `timeout_seconds` | | Release details. |

## Outputs

`base_url`, `otlp_endpoint`, `project_id`, `public_key`, `secret_key`, `admin_email`,
`admin_password`, `namespace`.
