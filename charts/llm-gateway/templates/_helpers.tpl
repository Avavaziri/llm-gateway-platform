{{- define "llm-gateway.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "llm-gateway.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else if contains (include "llm-gateway.name" .) .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name (include "llm-gateway.name" .) | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{- define "llm-gateway.selectorLabels" -}}
app.kubernetes.io/name: {{ include "llm-gateway.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "llm-gateway.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{ include "llm-gateway.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: llm-gateway-platform
{{- end }}

{{- define "llm-gateway.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "llm-gateway.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{- define "llm-gateway.image" -}}
{{- printf "%s:%s" .Values.image.repository (default .Chart.AppVersion .Values.image.tag) }}
{{- end }}

{{/* Stop early with a clear message instead of rendering a gateway that cannot start. */}}
{{- define "llm-gateway.validate" -}}
{{- if not .Values.config.providers }}
{{- fail "config.providers is empty: define at least one provider" }}
{{- end }}
{{- if not .Values.config.routes }}
{{- fail "config.routes is empty: define at least one route" }}
{{- end }}
{{- range $name, $route := .Values.config.routes }}
{{- range $route.targets }}
{{- if not (hasKey $.Values.config.providers .provider) }}
{{- fail (printf "config.routes.%s uses provider %q, which is not in config.providers" $name .provider) }}
{{- end }}
{{- end }}
{{- end }}
{{- if and .Values.auth.enabled (not .Values.auth.existingSecret) }}
{{- fail "auth.enabled is true but auth.existingSecret is empty: create a Secret with client tokens, or set auth.enabled=false behind your own auth" }}
{{- end }}
{{- $needsKeys := false }}
{{- range .Values.config.providers }}
{{- if and .api_key_env (not .drained) }}{{ $needsKeys = true }}{{ end }}
{{- end }}
{{- if and $needsKeys (not .Values.providerSecret.existingSecret) }}
{{- fail "a provider sets api_key_env but providerSecret.existingSecret is empty" }}
{{- end }}
{{- if and .Values.networkPolicy.enabled (not .Values.networkPolicy.ingressFrom) (or .Values.ingress.enabled .Values.metrics.serviceMonitor.enabled) }}
{{- fail "networkPolicy.ingressFrom is empty, which only lets pods in this namespace in: add your ingress controller's and Prometheus's namespaces, or the Ingress and the metrics scrape are blocked" }}
{{- end }}
{{- if lt (int .Values.terminationGracePeriodSeconds) 20 }}
{{- fail "terminationGracePeriodSeconds must be at least 20: the pod waits 5 s before stopping and needs time to finish calls in flight" }}
{{- end }}
{{- if and .Values.autoscaling.enabled (lt (int .Values.autoscaling.minReplicas) 2) .Values.podDisruptionBudget.enabled }}
{{- fail "autoscaling.minReplicas must be at least 2 when the PodDisruptionBudget is enabled" }}
{{- end }}
{{- end }}

{{- define "llm-gateway.resourceAttributes" -}}
{{- $pairs := list }}
{{- range $k, $v := . }}
{{- $pairs = append $pairs (printf "%s=%v" $k $v) }}
{{- end }}
{{- join "," $pairs }}
{{- end }}

{{/* Alert rules, shared by the PrometheusRule and the promtool tests in CI. */}}
{{- define "llm-gateway.alertRules" -}}
{{- $r := .Values.metrics.prometheusRule }}
- alert: LLMGatewayRequestsFailing
  expr: |
    sum(rate(llm_gateway_requests_total{result=~"unavailable|rate_limited"}[5m]))
      / clamp_min(sum(rate(llm_gateway_requests_total[5m])), 1e-9) > {{ $r.failedRequestRatio }}
  for: 5m
  labels:
    severity: critical
  annotations:
    summary: More than {{ mulf $r.failedRequestRatio 100 }}% of gateway requests are failing.
    runbook_url: {{ $r.runbookBaseUrl }}#provider-outage
- alert: LLMGatewayProviderCircuitOpen
  # Counts requests actually turned away by an open circuit, summed over pods: a per-pod
  # state gauge would miss half-open flapping and stay stale on a quiet provider.
  expr: sum by (provider) (rate(llm_gateway_provider_skips_total{reason="circuit_open"}[5m])) > 0
  for: 2m
  labels:
    severity: warning
  annotations:
    summary: "Circuit open for {{ "{{ $labels.provider }}" }}: traffic is going to the fallback."
    runbook_url: {{ $r.runbookBaseUrl }}#provider-outage
- alert: LLMGatewayHighFallbackRate
  expr: |
    sum(rate(llm_gateway_fallbacks_total[5m]))
      / clamp_min(sum(rate(llm_gateway_requests_total{result="ok"}[5m])), 1e-9) > {{ $r.fallbackRatio }}
  for: 5m
  labels:
    severity: warning
  annotations:
    summary: More than {{ mulf $r.fallbackRatio 100 }}% of answers come from a fallback provider.
    runbook_url: {{ $r.runbookBaseUrl }}#provider-outage
- alert: LLMGatewayProviderRateLimited
  expr: |
    sum by (provider) (rate(llm_gateway_provider_attempts_total{result="rate_limited"}[5m]))
      / clamp_min(sum by (provider) (rate(llm_gateway_provider_attempts_total[5m])), 1e-9) > {{ $r.rateLimitedRatio }}
  for: 5m
  labels:
    severity: warning
  annotations:
    summary: "{{ "{{ $labels.provider }}" }} is rate limiting more than {{ mulf $r.rateLimitedRatio 100 }}% of calls."
    runbook_url: {{ $r.runbookBaseUrl }}#429-rate-limit-cascade
- alert: LLMGatewayRetryBudgetExhausted
  expr: sum by (provider) (rate(llm_gateway_provider_skips_total{reason="retry_budget"}[5m])) > 0
  for: 10m
  labels:
    severity: warning
  annotations:
    summary: "Retries to {{ "{{ $labels.provider }}" }} are being refused by the retry budget."
    runbook_url: {{ $r.runbookBaseUrl }}#429-rate-limit-cascade
- alert: LLMGatewayProviderDrained
  expr: max by (provider) (llm_gateway_provider_drained) == 1
  for: 1h
  labels:
    severity: info
  annotations:
    summary: "{{ "{{ $labels.provider }}" }} has been drained for over an hour. Undrain it when the incident is over."
    runbook_url: {{ $r.runbookBaseUrl }}#failover-verification
{{- end }}
