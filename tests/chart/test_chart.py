"""Chart tests: render with `helm template` and check what Kubernetes would receive.

Run from the repository root:  uv run --project gateway pytest tests/chart
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from llm_gateway.config import parse_config

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "charts" / "llm-gateway"
FAKES = CHART / "ci" / "fakes-values.yaml"
EVERYTHING = CHART / "ci" / "everything-values.yaml"
HELM = shutil.which("helm")
if HELM is None and os.environ.get("CI") == "true":
    raise RuntimeError("helm is not installed: CI must run the chart tests, not skip them")
pytestmark = pytest.mark.skipif(HELM is None, reason="helm is not installed")


def render(*values_files, sets=(), expect_error=False):
    cmd = [HELM, "template", "gw", str(CHART), "--namespace", "llm"]
    for f in values_files:
        cmd += ["-f", str(f)]
    for s in sets:
        cmd += ["--set", s]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    if expect_error:
        assert proc.returncode != 0, "expected helm template to fail"
        return proc.stderr
    assert proc.returncode == 0, proc.stderr
    return [d for d in yaml.safe_load_all(proc.stdout) if d]


def by_kind(docs, kind):
    return [d for d in docs if d["kind"] == kind]


def deployment(docs):
    return by_kind(docs, "Deployment")[0]


def env_of(docs):
    container = deployment(docs)["spec"]["template"]["spec"]["containers"][0]
    return {e["name"]: e for e in container["env"]}


def test_defaults_refuse_to_render_without_providers():
    assert "config.providers is empty" in render(expect_error=True)


def test_auth_needs_a_secret_unless_switched_off():
    err = render(FAKES, sets=["auth.existingSecret="], expect_error=True)
    assert "auth.existingSecret is empty" in err
    env = env_of(render(FAKES, sets=["auth.enabled=false"]))
    assert env["GATEWAY_AUTH"]["value"] == "disabled" and "GATEWAY_CLIENT_TOKENS" not in env


def test_unknown_provider_in_a_route_is_caught():
    err = render(FAKES, sets=["config.routes.fast.targets[0].provider=nope"], expect_error=True)
    assert 'uses provider "nope"' in err


def test_api_keys_need_the_provider_secret():
    err = render(FAKES, sets=["providerSecret.existingSecret="], expect_error=True)
    assert "providerSecret.existingSecret is empty" in err


def test_schema_rejects_typos_in_gateway_config():
    err = render(FAKES, sets=["config.providers.primary.timeout=5"], expect_error=True)
    assert "timeout" in err and "additional" in err.lower()


def test_rendered_config_is_accepted_by_the_gateway_itself():
    cm = by_kind(render(FAKES), "ConfigMap")[0]
    config = parse_config(yaml.safe_load(cm["data"]["config.yaml"]))
    assert [t.provider for t in config.routes["default"].targets] == ["primary", "secondary"]
    assert config.providers["secondary"].max_tokens_field == "max_tokens"


def test_draining_a_provider_rolls_the_pods():
    before = deployment(render(FAKES))["spec"]["template"]["metadata"]["annotations"]
    after = deployment(render(FAKES, sets=["config.providers.primary.drained=true"]))
    after = after["spec"]["template"]["metadata"]["annotations"]
    assert before["checksum/config"] != after["checksum/config"]


def test_secrets_come_from_secret_refs_never_values():
    docs = render(FAKES)
    env = env_of(docs)
    assert env["GATEWAY_CLIENT_TOKENS"]["valueFrom"]["secretKeyRef"] == {
        "name": "llm-gateway-clients",
        "key": "tokens",
    }
    container = deployment(docs)["spec"]["template"]["spec"]["containers"][0]
    assert container["envFrom"] == [{"secretRef": {"name": "llm-provider-keys"}}]
    assert not by_kind(docs, "Secret")


def test_pods_run_locked_down():
    spec = deployment(render(FAKES))["spec"]["template"]["spec"]
    container = spec["containers"][0]
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["automountServiceAccountToken"] is False
    sc = container["securityContext"]
    assert sc["readOnlyRootFilesystem"] is True and sc["allowPrivilegeEscalation"] is False
    assert sc["capabilities"]["drop"] == ["ALL"]
    assert container["resources"]["limits"]["memory"]


def test_telemetry_settings_reach_the_pod():
    env = env_of(render(EVERYTHING))
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"]["value"].endswith(":4318")
    assert env["OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT"]["value"] == "NO_CONTENT"
    assert env["OTEL_RESOURCE_ATTRIBUTES"]["value"] == "deployment.environment.name=prod"


def test_everything_values_render_every_optional_object():
    kinds = {d["kind"] for d in render(EVERYTHING)}
    assert {
        "HorizontalPodAutoscaler",
        "PodDisruptionBudget",
        "Ingress",
        "NetworkPolicy",
        "ServiceMonitor",
        "PrometheusRule",
    } <= kinds
    deploy = deployment(render(EVERYTHING))
    assert "replicas" not in deploy["spec"]  # the HPA owns the replica count


def test_only_portable_api_groups_are_used():
    allowed = {
        "v1",
        "apps/v1",
        "autoscaling/v2",
        "policy/v1",
        "networking.k8s.io/v1",
        "monitoring.coreos.com/v1",
    }
    docs = render(EVERYTHING)
    assert {d["apiVersion"] for d in docs} <= allowed
    text = yaml.safe_dump_all(docs).lower()
    for cloud_marker in ("amazonaws.com", "azure.com", "cloud.google.com", "gke.io"):
        assert cloud_marker not in text


def test_draining_every_keyed_provider_needs_no_key_secret():
    docs = render(
        FAKES,
        sets=[
            "providerSecret.existingSecret=",
            "config.providers.primary.drained=true",
            "config.providers.secondary.drained=true",
        ],
    )
    assert deployment(docs)


def test_the_service_never_selects_the_test_pod():
    docs = render(FAKES)
    selector = by_kind(docs, "Service")[0]["spec"]["selector"]
    test_pod = by_kind(docs, "Pod")[0]
    labels = test_pod["metadata"]["labels"]
    assert not all(labels.get(k) == v for k, v in selector.items())


def test_network_policy_must_let_the_ingress_and_prometheus_in():
    err = render(EVERYTHING, sets=["networkPolicy.ingressFrom=null"], expect_error=True)
    assert "networkPolicy.ingressFrom is empty" in err
    policy = by_kind(render(EVERYTHING), "NetworkPolicy")[0]
    assert len(policy["spec"]["ingress"][0]["from"]) == 3


def test_the_ingress_publishes_the_api_only():
    ingress = by_kind(render(EVERYTHING), "Ingress")[0]
    paths = [p["path"] for r in ingress["spec"]["rules"] for p in r["http"]["paths"]]
    assert paths == ["/v1"], "metrics and health checks must stay inside the cluster"


def test_calls_in_flight_get_time_to_finish_when_pods_stop():
    docs = render(FAKES)
    grace = deployment(docs)["spec"]["template"]["spec"]["terminationGracePeriodSeconds"]
    shutdown = int(env_of(docs)["GATEWAY_SHUTDOWN_SECONDS"]["value"])
    assert shutdown >= 60, "must outlast the default 60 s request deadline"
    assert shutdown + 5 < grace, "preStop sleep plus shutdown must fit in the grace period"
    err = render(FAKES, sets=["terminationGracePeriodSeconds=10"], expect_error=True)
    assert "at least 20" in err
