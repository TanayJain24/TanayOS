# TanayOS

A local-first personal AI command center: one local website, one chat, every project and AI agent visible from one place.

- **Gemini is the model router.** It classifies ambiguous intent and picks the project/skills; deterministic command and safety rules remain in front of it.
- **The free stack executes routine work.** Gemini Flash, Groq Llama 70B, and Codestral handle focused edits, tests, and scans.
- **Codex is the priority engine.** Complex multi-file refactors and `--codex` / `#codex` requests run through the local Codex CLI.
- **Ollama keeps routing resilient.** Local Qwen takes over whenever Gemini routing is unavailable.
- Everything binds to `127.0.0.1`. Nothing is exposed to the network.

## Quick start

```bash
# one-time
brew install ollama && brew services start ollama
ollama pull qwen2.5
ollama pull qwen2.5vl:7b        # optional: local vision fallback for homework photos
scripts/setup.sh

# every time
scripts/dev.sh                  # API on :4200, UI on :4100 (opens the browser)
tanayos                        # full-screen terminal UI (from any directory while the venv is active)
```

Put free provider keys in `.env` as `GEMINI_API_KEY_1`, `GROQ_API_KEY_1`, and `MISTRAL_API_KEY_1`. Add numbered keys to each pool for automatic quota rotation.

## Run TanayOS always-on

`scripts/dev.sh` dies with its terminal. To keep the API and UI running (started at login, restarted if they crash), install
two macOS LaunchAgents — `com.tanayos.orchestrator` (`.venv/bin/python -m tanayos_orchestrator`) and `com.tanayos.web`
(`npm run dev` in `apps/web`), both `RunAtLoad` + `KeepAlive`:

```bash
scripts/service.sh status         # installed? running? are :4200 / :4100 answering? (safe to run any time)
scripts/service.sh --print [DIR]  # preview the plists (stdout, or write + plutil-lint them in DIR) — installs nothing
scripts/service.sh install        # stop scripts/dev.sh first (same ports), then write ~/Library/LaunchAgents/*.plist and load them
scripts/service.sh logs [orchestrator|web] [-f]   # data/logs/{orchestrator,web}{,.err}.log
scripts/service.sh uninstall      # unload + delete the plists
```

The jobs get a PATH with `/opt/homebrew/bin`, `/usr/local/bin` and Docker's CLI (`/Applications/Docker.app/Contents/Resources/bin`).
Re-run `install` after moving the repo or switching Node installs.

## When the backend is down

The web UI never fakes data. If the API on :4200 is unreachable it shows a red "TanayOS backend is offline" banner,
keeps the last real data on screen (greyed out), disables sending in chat, and reconnects automatically (≤5 s backoff),
refreshing everything when the API is back. `/launch` waits ("Waiting for TanayOS backend…") and then continues.

Mock/demo data is opt-in only: open the UI with `?mock=1` (remembered for that tab; `?mock=0` turns it off) or build with
`NEXT_PUBLIC_TANAYOS_MOCK=1`.

## How chat is routed

| You say | Goes to |
|---|---|
| "Fix the login bug in Pantheon" | Free-stack executor selected by Gemini Flash |
| "Refactor authentication across multiple services #codex" | Codex priority executor in your project folder |
| "What's running?" / "What's blocked?" | System state (no LLM) |
| "How much model usage have I used?" | Model usage records |
| "What's the derivative of x² sin x?" | Gemini API → local Qwen |
| Photo of homework | Gemini vision → local `qwen2.5vl` → "Open in ChatGPT" handoff |
| "Delete the prod DB in Pantheon" | Refused from free text. You confirm with an explicit `/start` |

Slash commands: `/projects /agents /status [project] /usage /models /start <project> <prompt> /stop <agent-id> /help`.

## Agent safety

- Agents work in place in the project folder: no new branches, no extra folders, nothing named TanayOS in your repos.
- `CODEX_PRIORITY` uses a non-interactive `codex exec` subprocess scoped to the selected project path.
- Pushes only happen when you click Push (Pantheon: staging first, main only after you verify staging).
- Provider quota failures rotate to the next configured key before surfacing an error.

## Layout

```
apps/web/                 Next.js UI (project orbit, chat, live terminal, models, tasks)
services/orchestrator/    FastAPI + SQLite + event bus + WebSocket (the only server)
services/model-router/    Gemini-first router, Ollama fallback, free-stack/Codex executors, Textual CLI
services/agent-manager/   Legacy PTY agent lifecycle and progress compatibility layer
packages/py-core/         Shared Pydantic models + interfaces
packages/types/           TypeScript mirror of the models
projects/*.yaml           One config per project (path, aliases, commands, skills)
skills/<name>/skill.md    Context injected into agents for that project
docs/CONTRACTS.md         API, WebSocket, and chat-flow contract
infrastructure/           docker-compose for Neo4j (optional, Phase 4)
```

Add a project: drop a YAML file in `projects/` (copy an existing one) and restart, or `POST /api/projects`.

## Tests

`scripts/test.sh` runs the Python suites. Run `cd apps/web && npm run build` for the UI.

## Roadmap

Phases done: 1 (UI), 2 (backend), 3 (Gemini/Ollama router), 5 (free stack + Codex), 6 (skills), 9 (usage, partly).
Next: Neo4j graph (4), file organization (7), Playwright staging checks (8), macOS menu bar app (10).
