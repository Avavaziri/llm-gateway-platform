import pytest

from llm_gateway.config import ConfigError, parse_config

BASE = {
    "providers": {
        "a": {"kind": "anthropic", "base_url": "https://api.anthropic.com/"},
        "b": {"kind": "openai", "base_url": "https://api.openai.com/v1", "max_concurrency": 4},
    },
    "routes": {
        "default": {"targets": [{"provider": "a", "model": "m1"}, {"provider": "b", "model": "m2"}]}
    },
}


def test_valid_config_parses_with_defaults():
    cfg = parse_config(BASE)
    assert cfg.providers["a"].base_url == "https://api.anthropic.com"
    assert cfg.providers["b"].max_concurrency == 4
    assert [t.provider for t in cfg.routes["default"].targets] == ["a", "b"]
    assert cfg.routes["default"].attempts_per_target == 2
    assert cfg.resilience.breaker_failure_threshold == 5


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda c: c["providers"]["a"].update(kind="bedrock"), "kind must be one of"),
        (lambda c: c["providers"]["a"].update(base_url="ftp://x"), "base_url"),
        (lambda c: c["providers"]["a"].update(timeout=3), "unknown key"),
        (
            lambda c: c["routes"]["default"]["targets"].append({"provider": "z", "model": "m"}),
            "'z' is not defined",
        ),
        (lambda c: c["routes"]["default"].update(targets=[]), "non-empty list"),
        (lambda c: c.update(resilience={"breaker_failure_threshold": 2.5}), "whole number"),
        (lambda c: c.update(resilience={"retry_budget_ratio": -1}), "positive"),
        (lambda c: c.update(extra=1), "unknown key"),
        (lambda c: c["providers"]["b"].update(max_concurrency=True), "positive"),
    ],
)
def test_invalid_configs_are_rejected(mutate, message):
    import copy

    cfg = copy.deepcopy(BASE)
    mutate(cfg)
    with pytest.raises(ConfigError, match=message):
        parse_config(cfg)
