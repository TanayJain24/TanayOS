# TanayOS contracts

Source of truth for how the pieces talk. Python models: `packages/py-core/tanayos_core/models.py`.
TS mirror: `packages/types/src/index.ts`. Change both together.

## Processes & ports (all bind 127.0.0.1 only — never 0.0.0.0)

| Piece | Port | Notes |
|---|---|---|
| `apps/web` (Next.js) | 4100 | UI. Talks only to the orchestrator. |
| `services/orchestrator` (FastAPI) | 4200 | The only server. Imports model-router + agent-manager as libraries. |
| Ollama | 11434 | `qwen3:8b` (router/chat), `qwen2.5vl:7b` (vision fallback, optional) |

Pantheon dev uses 3000, so TanayOS avoids it.

## Python layout

One venv at repo root `.venv`. Installed editable:
`packages/py-core` (`tanayos_core`), `services/model-router` (`tanayos_router`),
`services/agent-manager` (`tanayos_agents`), `services/orchestrator` (`tanayos_orchestrator`).

- `tanayos_router` exports `build_router(settings) -> Router` and `build_answerer(settings, usage_sink) -> Answerer`.
- `tanayos_agents` exports `build_agent_manager(bus: EventBus, data_dir: Path) -> AgentManager` and
  `build_claude_usage_monitor(settings) -> ClaudeUsageMonitor`.
- `usage_sink` is `async (UsageRecord) -> None`; the orchestrator persists it.

Settings come from env / `.env` at repo root (see `.env.example`). Data lives in `data/` at repo root
(gitignored): `data/tanayos.db`, `data/agents/<agent_id>.log`, `data/worktrees/...` is NOT used —
worktrees live next to the repo (see agent-manager README).

## REST (prefix `/api`)

| Method | Path | Body / Query | Returns |
|---|---|---|---|
| GET | `/health` | | `{ok, ollama: bool, gemini: bool, claude_cli: bool}` |
| GET | `/projects` | | `Project[]` (with git + counts) |
| GET | `/projects/{id}` | | `{project: Project, agents: Agent[], tasks: Task[], activity: Event[]}` |
| POST | `/projects` | `ProjectConfig` | `Project` (also writes `projects/<id>.yaml`) |
| PATCH | `/projects/{id}` | `{status?, description?}` | `Project` |
| GET | `/tasks` | `?project_id&status` | `Task[]` |
| POST | `/tasks` | `Task` (partial) | `Task` |
| PATCH | `/tasks/{id}` | partial | `Task` |
| GET | `/agents` | `?project_id&active=1` | `Agent[]` |
| POST | `/agents` | `{project_id, prompt, task_id?, use_worktree?}` | `Agent` |
| POST | `/agents/{id}/stop` | | `Agent` |
| POST | `/agents/{id}/restart` | | `Agent` |
| POST | `/agents/{id}/input` | `{text}` | `{ok}` |
| GET | `/agents/{id}/output` | `?since=0` | `{chunks: string[], next: int}` |
| GET | `/agents/{id}/diff` | | `{diff: string}` |
| POST | `/chat` | `ChatRequest` | `ChatMessage` (assistant reply; may set `agent_id` / `handoff_url`) |
| GET | `/chat/history` | `?conversation_id=default&limit=100` | `ChatMessage[]` |
| GET | `/models` | | `ModelInfo[]` |
| GET | `/usage/claude` | | `ClaudeUsageSnapshot` |
| GET | `/usage/summary` | `?days=1` | `{by_model: {...}, by_project: {...}, records: UsageRecord[]}` |
| GET | `/activity` | `?limit=50&project_id` | `Event[]` |

Datetimes are ISO-8601 UTC strings.

## WebSocket `/ws`

Server → client: every `Event` as JSON (`{id,type,ts,project_id,agent_id,task_id,data}`).
On connect, the server sends `{"type":"hello","data":{"projects":[...],"agents":[...],"usage":ClaudeUsageSnapshot}}`.

`agent.output` data: `{chunk: string, seq: int}` (raw PTY text incl. ANSI — the UI renders with xterm.js).
`agent.status` data: `{status, exit_code?}`.
`usage.warning` data: `{level, window, percent, message}`.
`chat.message` data: `ChatMessage`.

Client → server: `{"type":"agent.input","agent_id":"...","text":"..."}` (optional; REST works too).

## Chat flow (orchestrator)

1. Slash command? (`/projects`, `/agents`, `/status`, `/start <project> <prompt>`, `/stop <agent>`, `/usage`, `/models`) → deterministic handler, no LLM.
2. `router.route(message, projects, has_image)` → `RouterDecision`.
3. By intent:
   - `system_query` / `usage_query` → answered from SQLite / agent manager / usage monitor (formatted text, no LLM).
   - `coding_task` → create Task → `agent_manager.start(project, prompt, skill_context)` → reply with `agent_id`.
   - `command` → deterministic action where possible.
   - everything else → `answerer.answer(...)` with project/skill context.
4. Persist user + assistant `ChatMessage`, publish `chat.message`.

## Claude usage warnings

Read-only scan of `~/.claude/projects/**/*.jsonl` (assistant messages carry `message.usage`).
Windows: rolling 5h and 7d. Thresholds from env `CLAUDE_LIMIT_5H_TOKENS`, `CLAUDE_LIMIT_7D_TOKENS`
(rough defaults; user calibrates). Levels: ok <60%, warn ≥60%, high ≥80%, critical ≥95%.
On crossing upward into warn/high/critical: publish `usage.warning` + macOS notification via `osascript`.
Anthropic doesn't publish exact plan limits; these are self-calibrated estimates — say so in the UI.

## External answer chain

- General question: Gemini API (`GEMINI_API_KEY`, free tier) → local qwen3:8b.
- Image: Gemini API vision → local `qwen2.5vl:7b` (if pulled) → handoff: reply text explains + `handoff_url="https://chatgpt.com/"`.
- Daily Gemini request count tracked in SQLite; stop at `GEMINI_DAILY_LIMIT` (default 200) and fall through.
- No scraping or automating the ChatGPT/Gemini consumer web apps.
