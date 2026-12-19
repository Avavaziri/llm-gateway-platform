"""Pull the alert rules out of the rendered chart so promtool can check and unit-test them.

helm template x charts/llm-gateway -f charts/llm-gateway/ci/everything-values.yaml \
  | python scripts/extract_alert_rules.py > build/alert-rules.yaml
"""

import sys

import yaml


def main() -> int:
    for doc in yaml.safe_load_all(sys.stdin):
        if doc and doc.get("kind") == "PrometheusRule":
            yaml.safe_dump({"groups": doc["spec"]["groups"]}, sys.stdout, sort_keys=False)
            return 0
    print("no PrometheusRule in the input", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
