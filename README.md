# TanayOS

A local-first personal AI command center: one local website, one chat, every project and AI agent visible from one place.

- **Claude Code is the coding workforce.** Coding requests launch `claude` directly in your project folder, on the branch you have checked out (the same folder you use in VS Code); output streams live into the UI.
- **The local model (`qwen3:4b-instruct` via Ollama) is the router.** It classifies intent and picks the project/skills. It never edits code.
- **Facts come from code, not LLMs.** "What's running?" or "how much Claude have I used?" are answered from system state.
- Everything binds to `127.0.0.1`. Nothing is exposed to the network.

## Quick start

```bash
# one-time
brew install ollama && brew services start ollama
ollama pull qwen3:4b-instruct
ollama pull qwen2.5vl:7b        # optional: local vision fallback for homework photos
scripts/setup.sh

# every time
scripts/dev.sh                  # API on :4200, UI on :4100 (opens the browser)
```

Put your free Gemini API key (https://aistudio.google.com) in `.env` as `GEMINI_API_KEY=` to enable general questions and image questions.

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
| "Fix the login bug in Pantheon" | Claude Code agent working in your Pantheon folder (asks before any push) |
| "What's running?" / "What's blocked?" | System state (no LLM) |
| "How much Claude have I used?" | Usage monitor reading `~/.claude/projects/**/*.jsonl` |
| "What's the derivative of x² sin x?" | Gemini API → local Qwen |
| Photo of homework | Gemini vision → local `qwen2.5vl` → "Open in ChatGPT" handoff |
| "Delete the prod DB in Pantheon" | Refused from free text. You confirm with an explicit `/start` |

Slash commands: `/projects /agents /status [project] /usage /models /start <project> <prompt> /stop <agent-id> /help`.

## Claude usage warnings

The usage monitor totals tokens over a rolling 5h window and a rolling 7-day window and warns once at 80% and once at 90% (UI toast + macOS notification), re-arming only after usage drops below 75%.
Limits are set in `.env` (`CLAUDE_LIMIT_5H_TOKENS`, `CLAUDE_LIMIT_7D_TOKENS`). They are **self-calibrated estimates**: Anthropic doesn't publish exact plan limits.
If you hit a real rate limit, set the limit to the number shown at that moment.

## Agent safety

- Agents work in place in the project folder: no new branches, no extra folders, nothing named TanayOS in your repos.
- One Claude session per folder: extra requests queue, and if you already have a Claude session open there (VS Code, terminal), TanayOS refuses to start.
- Pushes only happen when you click Push (Pantheon: staging first, main only after you verify staging).
- `--permission-mode acceptEdits` plus an allowlist of tools: edits, tests, builds, and local git commit. No push, no `--dangerously-skip-permissions`.
- Spawned agents use `--strict-mcp-config`, so your personal MCP connectors aren't loaded.
- Worktrees are never auto-deleted.

## Layout

```
apps/web/                 Next.js UI (project orbit, chat, live terminal, models, tasks)
services/orchestrator/    FastAPI + SQLite + event bus + WebSocket (the only server)
services/model-router/    Ollama/Gemini providers, hybrid rules+LLM router, answer chain
services/agent-manager/   Claude Code launcher (PTY, in-place runs, progress, streaming) + usage monitor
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

Phases done: 1 (UI), 2 (backend), 3 (Ollama router), 5 (Claude Code), 6 (skills), 9 (usage, partly).
Next: Neo4j graph (4), file organization (7), Playwright staging checks (8), macOS menu bar app (10).
