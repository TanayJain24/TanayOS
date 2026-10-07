#!/usr/bin/env bash
# Start TanayOS: orchestrator (127.0.0.1:4200) + web UI (127.0.0.1:4100). Ctrl-C stops both.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
[ -f .env ] || cp .env.example .env
[ -d .venv ] || { echo "Run scripts/setup.sh first"; exit 1; }
[ -d apps/web/node_modules ] || (cd apps/web && npm install)

curl -s -m 1 http://127.0.0.1:11434/api/tags >/dev/null || echo "⚠  Ollama isn't running (brew services start ollama). Routing falls back to rules only."

.venv/bin/python -m tanayos_orchestrator &
API=$!
(cd apps/web && npm run dev) &
WEB=$!
trap 'kill $API $WEB 2>/dev/null' EXIT INT TERM
sleep 4 && open http://127.0.0.1:4100 || true
wait
