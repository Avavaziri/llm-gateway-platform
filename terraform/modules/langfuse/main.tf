locals {
  base_url    = "http://${var.name}-web.${var.namespace}.svc.cluster.local:3000"
  init_secret = "${var.name}-init"

  init_env_names = [
    "LANGFUSE_INIT_ORG_ID", "LANGFUSE_INIT_ORG_NAME",
    "LANGFUSE_INIT_PROJECT_ID", "LANGFUSE_INIT_PROJECT_NAME",
    "LANGFUSE_INIT_PROJECT_PUBLIC_KEY", "LANGFUSE_INIT_PROJECT_SECRET_KEY",
    "LANGFUSE_INIT_USER_EMAIL", "LANGFUSE_INIT_USER_NAME", "LANGFUSE_INIT_USER_PASSWORD",
  ]

  small = {
    langfuse = {
      resources = {
        requests = { cpu = "100m", memory = "512Mi" }
        limits   = { memory = "2Gi" }
      }
    }
    clickhouse = {
      cluster = {
        replicas  = 1
        storage   = { size = "10Gi" }
        resources = { requests = { cpu = "250m", memory = "1Gi" }, limits = { memory = "2Gi" } }
      }
      keeper = {
        replicas  = 1
        storage   = { size = "2Gi" }
        resources = { requests = { cpu = "50m", memory = "128Mi" }, limits = { memory = "512Mi" } }
      }
    }
    postgresql = { storage = { requestedSize = "2Gi" } }
    redis      = { dataStorage = { requestedSize = "1Gi" } }
    s3 = {
      # SeaweedFS reserves room in volume-sized pieces: 1000 MB each by default, more than a
      # small disk can spare, and uploads then fail with "internal error".
      master = { volumeSizeLimitMB = 100 }
      allInOne = {
        data      = { size = "5Gi" }
        resources = { requests = { cpu = "100m", memory = "256Mi" }, limits = { cpu = "1", memory = "1Gi" } }
      }
    }
  }

  values = {
    fullnameOverride = var.name
    langfuse = {
      # Sign-in redirects go here; localhost:3000 matches kubectl port-forward.
      nextauth = { url = var.public_url == null ? "http://localhost:3000" : var.public_url }
      features = { telemetryEnabled = var.telemetry_enabled, signUpDisabled = true }
      additionalEnv = [for env in local.init_env_names : {
        name      = env
        valueFrom = { secretKeyRef = { name = local.init_secret, key = env } }
      }]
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

resource "helm_release" "cert_manager" {
  count = var.install_cert_manager ? 1 : 0

  name             = "cert-manager"
  namespace        = "cert-manager"
  create_namespace = true
  repository       = "oci://quay.io/jetstack/charts"
  chart            = "cert-manager"
  version          = var.cert_manager_version
  values           = [yamlencode({ crds = { enabled = true } })]
  wait             = true
  timeout          = 300
}

resource "helm_release" "clickhouse_operator" {
  count = var.install_clickhouse_operator ? 1 : 0

  name             = "clickhouse-operator"
  namespace        = "clickhouse-operator"
  create_namespace = true
  repository       = "oci://ghcr.io/clickhouse"
  chart            = "clickhouse-operator-helm"
  version          = var.clickhouse_operator_version
  wait             = true
  timeout          = 300

  depends_on = [helm_release.cert_manager]
}

resource "random_uuid" "public_key" {}
resource "random_uuid" "secret_key" {}

resource "random_password" "admin" {
  length  = 24
  special = false
}

resource "kubernetes_secret_v1" "init" {
  metadata {
    name      = local.init_secret
    namespace = var.namespace
  }
  data = {
    LANGFUSE_INIT_ORG_ID             = var.organization.id
    LANGFUSE_INIT_ORG_NAME           = var.organization.name
    LANGFUSE_INIT_PROJECT_ID         = var.project.id
    LANGFUSE_INIT_PROJECT_NAME       = var.project.name
    LANGFUSE_INIT_PROJECT_PUBLIC_KEY = "pk-lf-${random_uuid.public_key.result}"
    LANGFUSE_INIT_PROJECT_SECRET_KEY = "sk-lf-${random_uuid.secret_key.result}"
    LANGFUSE_INIT_USER_EMAIL         = var.admin_email
    LANGFUSE_INIT_USER_NAME          = "Admin"
    LANGFUSE_INIT_USER_PASSWORD      = random_password.admin.result
  }

  depends_on = [kubernetes_namespace_v1.this]
}

resource "helm_release" "langfuse" {
  name       = var.name
  namespace  = var.namespace
  repository = "https://langfuse.github.io/langfuse-k8s"
  chart      = "langfuse"
  version    = var.chart_version

  values = concat(
    var.size == "small" ? [yamlencode(local.small)] : [],
    [yamlencode(local.values)],
    var.extra_values,
  )
  wait    = true
  timeout = var.timeout_seconds

  depends_on = [
    kubernetes_namespace_v1.this,
    kubernetes_secret_v1.init,
    helm_release.clickhouse_operator,
  ]
}
