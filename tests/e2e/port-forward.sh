#!/usr/bin/env bash
# Port-forwards for the e2e drill. Re-run after the gateway pods roll.
# Usage: tests/e2e/port-forward.sh [gateway|fakes|langfuse]...
set -euo pipefail

forward() { # namespace service local-port remote-port
  pkill -f "port-forward -n $1 svc/$2 " 2>/dev/null || true
  nohup kubectl port-forward -n "$1" "svc/$2" "$3:$4" > "/tmp/pf-$2.log" 2>&1 &
  for _ in $(seq 1 60); do
    if curl -fsS -o /dev/null "http://127.0.0.1:$3$5"; then return 0; fi
    sleep 1
  done
  echo "port-forward to $2 did not come up" >&2
  cat "/tmp/pf-$2.log" >&2
  return 1
}

for target in "$@"; do
  case "$target" in
    gateway) forward llm-gateway llm-gateway 8080 80 /healthz ;;
    fakes)
      forward llm-fakes fake-primary 8081 80 /healthz
      forward llm-fakes fake-secondary 8082 80 /healthz
      ;;
    langfuse) forward langfuse langfuse-web 3000 3000 /api/public/health ;;
    *) echo "unknown target $target" >&2; exit 2 ;;
  esac
done
