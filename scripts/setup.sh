#!/usr/bin/env bash
# One-time setup: Python venv + editable packages, web deps.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
python3 -m venv .venv
.venv/bin/pip install -q -e packages/py-core
for s in model-router agent-manager orchestrator; do .venv/bin/pip install -q -e "services/$s[test]" 2>/dev/null || .venv/bin/pip install -q -e "services/$s"; done
.venv/bin/pip install -q pytest
(cd apps/web && npm install)
[ -f .env ] || cp .env.example .env
echo "Done. Start with: scripts/dev.sh"
