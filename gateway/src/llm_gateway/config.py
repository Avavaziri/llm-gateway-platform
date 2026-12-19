"""Routing configuration: which providers exist and which order a route tries them in.

The file is YAML, mounted from a ConfigMap by the Helm chart. Unknown keys are errors,
so a typo in a values file fails at start-up instead of being silently ignored.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROVIDER_KINDS = ("anthropic", "openai")


class ConfigError(ValueError):
    """The routing configuration is invalid."""


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    kind: str
    base_url: str
    api_key_env: str | None = None
    auth_header: str = "Authorization"
    max_tokens_field: str = "max_completion_tokens"
    api_version: str | None = None
    timeout_seconds: float = 30.0
    max_concurrency: int = 32
    drained: bool = False
    extra_headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Target:
    provider: str
    model: str


@dataclass(frozen=True)
class Route:
    name: str
    targets: tuple[Target, ...]
    attempts_per_target: int = 2


@dataclass(frozen=True)
class Resilience:
    breaker_failure_threshold: int = 5
    breaker_open_seconds: float = 30.0
    retry_base_delay_seconds: float = 0.2
    retry_max_delay_seconds: float = 2.0
    retry_budget_ratio: float = 0.2
    retry_budget_burst: float = 10.0
    default_rate_limit_cooldown_seconds: float = 1.0
    max_rate_limit_cooldown_seconds: float = 120.0
    request_deadline_seconds: float = 60.0


@dataclass(frozen=True)
class GatewayConfig:
    providers: dict[str, ProviderConfig]
    routes: dict[str, Route]
    resilience: Resilience = field(default_factory=Resilience)


def _check_keys(where: str, data: dict[str, Any], allowed: set[str], required: set[str]) -> None:
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {sorted(unknown)}")
    missing = required - set(data)
    if missing:
        raise ConfigError(f"{where}: missing key(s) {sorted(missing)}")


def _positive(where: str, value: Any, *, integer: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ConfigError(f"{where} must be a positive number, got {value!r}")
    if integer and not isinstance(value, int):
        raise ConfigError(f"{where} must be a whole number, got {value!r}")
    return value


def _provider(name: str, data: Any) -> ProviderConfig:
    where = f"providers.{name}"
    if not isinstance(data, dict):
        raise ConfigError(f"{where} must be a mapping")
    allowed = {f for f in ProviderConfig.__dataclass_fields__ if f != "name"}
    _check_keys(where, data, allowed, {"kind", "base_url"})
    if data["kind"] not in PROVIDER_KINDS:
        raise ConfigError(f"{where}.kind must be one of {PROVIDER_KINDS}, got {data['kind']!r}")
    base_url = str(data["base_url"]).rstrip("/")
    if not base_url.startswith(("https://", "http://")):
        raise ConfigError(f"{where}.base_url must start with https:// or http://")
    for key in ("timeout_seconds",):
        if key in data:
            _positive(f"{where}.{key}", data[key])
    if "max_concurrency" in data:
        _positive(f"{where}.max_concurrency", data["max_concurrency"], integer=True)
    headers = data.get("extra_headers", {}) or {}
    if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
        raise ConfigError(f"{where}.extra_headers must map header names to strings")
    return ProviderConfig(name=name, **{**data, "base_url": base_url, "extra_headers": headers})


def _route(name: str, data: Any, providers: dict[str, ProviderConfig]) -> Route:
    where = f"routes.{name}"
    if not isinstance(data, dict):
        raise ConfigError(f"{where} must be a mapping")
    _check_keys(where, data, {"targets", "attempts_per_target"}, {"targets"})
    raw_targets = data["targets"]
    if not isinstance(raw_targets, list) or not raw_targets:
        raise ConfigError(f"{where}.targets must be a non-empty list")
    targets = []
    for i, t in enumerate(raw_targets):
        if not isinstance(t, dict):
            raise ConfigError(f"{where}.targets[{i}] must be a mapping")
        _check_keys(f"{where}.targets[{i}]", t, {"provider", "model"}, {"provider", "model"})
        if t["provider"] not in providers:
            raise ConfigError(f"{where}.targets[{i}].provider {t['provider']!r} is not defined")
        targets.append(Target(provider=t["provider"], model=str(t["model"])))
    attempts = data.get("attempts_per_target", 2)
    _positive(f"{where}.attempts_per_target", attempts, integer=True)
    return Route(name=name, targets=tuple(targets), attempts_per_target=attempts)


def parse_config(data: Any) -> GatewayConfig:
    if not isinstance(data, dict):
        raise ConfigError("config must be a mapping")
    _check_keys("config", data, {"providers", "routes", "resilience"}, {"providers", "routes"})
    if not isinstance(data["providers"], dict) or not data["providers"]:
        raise ConfigError("providers must be a non-empty mapping")
    providers = {n: _provider(n, p) for n, p in data["providers"].items()}
    if not isinstance(data["routes"], dict) or not data["routes"]:
        raise ConfigError("routes must be a non-empty mapping")
    routes = {n: _route(n, r, providers) for n, r in data["routes"].items()}
    raw_res = data.get("resilience") or {}
    if not isinstance(raw_res, dict):
        raise ConfigError("resilience must be a mapping")
    _check_keys("resilience", raw_res, set(Resilience.__dataclass_fields__), set())
    for key, value in raw_res.items():
        _positive(f"resilience.{key}", value, integer=key == "breaker_failure_threshold")
    return GatewayConfig(providers=providers, routes=routes, resilience=Resilience(**raw_res))


def load_config(path: str | Path) -> GatewayConfig:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc
    return parse_config(yaml.safe_load(text))
