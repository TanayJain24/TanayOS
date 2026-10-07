#!/usr/bin/env bash
# Run each Python service's tests separately (their conftests share module names).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for s in orchestrator model-router agent-manager; do
  echo "== $s"; (cd "$ROOT/services/$s" && "$ROOT/.venv/bin/python" -m pytest -q tests)
done
