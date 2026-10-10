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
| GET | `/conversations` | `?limit=200` | `Conversation[]` = `{id, title, created_at, updated_at, message_count}` newest-updated first |
| POST | `/conversations` | `{title?}` | `Conversation` (`title: "New chat"`, auto-titled from the first user message) |
| GET / PATCH / DELETE | `/conversations/{id}` | PATCH `{title}` | `Conversation` / `{deleted: id}` (DELETE removes its messages; 404 unknown) |

Chat routing is conversation-aware: follow-ups ("yes", "implement that", "code it up", "no no that's for <project> …")
resolve deterministically against the previous request in the same conversation (runs a pending `suggested_command`,
or starts Claude with the previous request + the local plan + the follow-up). The LLM router gets the last
`ROUTER_HISTORY_MESSAGES` (default 6, 0 = off) turns of the current conversation only. Unprompted assistant messages
(ship summaries) go to the conversation that started the task/agent, else the most recently updated one.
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

## Ship workflow (per-project `ship:` in projects/*.yaml → `ShipConfig`)

Pantheon uses it: the agent edits `TanayCoding/Pantheon` directly on `staging` (no worktree), and Pantheon's
own CLAUDE.md is in force because Claude Code runs in that folder.

Flow, driven by the orchestrator's `ShipService`, which is deterministic with no LLM involved:
1. Coding task for a project with `use_worktree: false`. If an agent is already active in that folder, the
   prompt joins `ShipState.queue` (stage `queued`) and starts when the folder frees up.
2. Pre-flight: current branch must equal `ship.branch` (otherwise fail with a clear message; never auto-checkout
   over uncommitted work). If `pull_before_start`, run `git pull --ff-only`; on failure stop and report.
3. Start the agent with `use_worktree=False`. Prompt includes: "Commit your work on `<branch>`. Do NOT push.
   TanayOS will ask the user before any push." The one Claude session may spawn its own subagents.
4. On `agent.completed`: run each `ship.checks` command in the project folder (stage `checking`); stream output as
   `ship.updated` step details. Any failure → `checks_failed` (user can re-run checks or start a fix agent).
5. If `open_local_after`: if nothing listens on `development.port`, start `development.command` as a managed
   process (not tied to the agent; publishes `server.started` with the project id when newly started), wait until
   `http://localhost:<port>` responds (timeout 120s). The browser is NOT opened: `local_url` is set and
   `ready_notice = true` (UI shows "Task done — Open localhost"; cleared by `POST .../ship/ack` or the next run).
   Stage `ready_to_push`, `can_push` = commits_ahead > 0.
6. `POST /api/projects/{id}/ship/push {confirm: true}` (from the user's click only): re-verify branch, run
   `push_command`. Stage `pushed`, `can_promote` true.
7. `POST /api/projects/{id}/ship/promote {confirm: true, verified_staging: true}`: only allowed when stage is
   `pushed` (or local branch == origin/branch after `git fetch`), never force. Runs `promote_command`.
   Stage `promoted`.
Agents never push. Their allowed tools have no `git push`, and pushes only happen through these two endpoints.

REST:
| GET | `/projects/{id}/ship` | | `ShipState` |
| POST | `/projects/{id}/ship/checks` | | re-run checks → `ShipState` |
| POST | `/projects/{id}/ship/push` | `{confirm: true}` | `ShipState` (400 without confirm) |
| POST | `/projects/{id}/ship/promote` | `{confirm: true, verified_staging: true}` | `ShipState` |
| POST | `/projects/{id}/ship/ack` | | clears `ready_notice` → `ShipState` |
| GET | `/projects/{id}/attention` | | `ProjectAttention[]` |
| POST | `/projects/{id}/attention/clear` | `{kind?}` | `Project` (see "Project attention") |
| POST | `/projects/{id}/dev-server/start` / `stop` | start: `{open?: bool}` (default false; true opens the browser when ready) | `{running, url, pid}` |
| GET | `/projects/{id}/dev-server` | | `{running, url, pid, managed: bool}` |

WS: `ship.updated` data = `ShipState`. Project detail response gains `ship: ShipState | null`.

Implementation notes (orchestrator `ship.py` / `devserver.py`):
- In place is the default for every project. `POST /api/agents` for an in-place project returns the `Agent` (200) when it
  started, `202 {queued: true, position, task_id, ship: ShipState}` when queued, `409 {detail}` when pre-flight failed
  (wrong branch, pull failed), `503` when the agent manager isn't loaded.
- `ShipState` also carries `branch` (ship.branch) and `current_branch` (live `git rev-parse --abbrev-ref HEAD`; null for
  non-git folders). GET `/ship` refreshes `current_branch` and `commits_ahead` locally (no network).
- Queue drains after the previous run's checks/dev-server step finish (never two sessions in a folder at once).
- Non-git folders: branch/pull/commits steps are `skipped`; push is unavailable. No `branch` set → no branch rule.
- Push/promote: 400 without the confirm flags; 409 with a message when preconditions fail; a failed git push returns
  200 with the `push`/`promote` step `failed` (stage back to `ready_to_push` / `pushed`). Commands containing force,
  delete, mirror, `+refspec` or `--no-verify` are rejected. `can_promote` needs a `promote_command`.
- Dev server: `{running, url, pid, managed, listening, log}`; `stop` only kills servers TanayOS started; on orchestrator
  shutdown managed servers stop, user-started ones are left alone. `TANAYOS_NO_OPEN=1` disables `open`.
- Hello WS payload gains `ship: {project_id: ShipState}`.

## Project attention (orchestrator `attention.py`)

`Project.attention: ProjectAttention[]` (most urgent first) = why a project wants the user. Derived on every read
(`GET /projects`, WS hello) — `{kind, message, created_at, conversation_id?, command?, label?, url?}`:
- `needs_answer`: `ShipState.questions` non-empty. Filled from `ShipReport.questions` (the ship-report block now has
  `"questions": [..]`); an explicit key wins, otherwise a heuristic takes "…?" sentences addressed to the user from the
  final paragraph of Claude's result. Cleared by the next run, by a chat message routed to that project (not status /
  usage questions), or by `attention/clear`. The ready chat summary lists them under "Claude needs your answer".
- `needs_confirmation`: an assistant message (last 48 h, 30 newest conversations) with a `suggested_command` and no
  user message after it in its conversation; project from `/start <project>` or `route.project`. `command`/`label`/
  `conversation_id` let the UI run it.
- `checks_failed` / `agent_failed`: ship stage `checks_failed` / `failed`. `ready_to_push`: stage `ready_to_push`.
  `task_done`: `ShipState.ready_notice` (`url` = local_url).
Order: needs_answer, needs_confirmation, checks_failed, agent_failed, ready_to_push, task_done.
`POST .../attention/clear {kind?}` (no kind = all): `task_done` acks the ship notice, `needs_answer` clears the
questions, the others are hidden until the run/stage (or the suggestion) changes (persisted in `data/attention.json`).
Live: whenever a project's attention changes (after `ship.updated`, after each chat reply, after a clear) the server
publishes `project.updated` with `data = {project: Project, reason: "attention"}` (not stored as activity).
The web UI shows it on the right-hand project rail; with no `attention` field (older server / mock) it derives the same
items from `ShipState` + the open conversation.

## Progress & reports

**Live progress.** The agent manager parses Claude's stream-json into `Agent.progress: AgentProgress`
(`{todos: [{content, status}], done, total, percent|null, current|null, subagents: [{id, description, status:
running|completed|failed, started_at, finished_at}], tool_calls}`):
- `TodoWrite` input `{todos}` replaces the plan; newer `TaskCreate`/`TaskUpdate` tools add/update items the same way.
- `Agent`/`Task` tool_use in the main session (`parent_tool_use_id` null) → subagent `running`; its tool_result →
  `completed` (`is_error` → `failed`). Calls made inside subagents only count toward `tool_calls`/`current`.
- `current` = the in_progress todo, else the latest tool activity ("Editing visualization/server.py").
- WS event `agent.progress`, `data` = `AgentProgress`. Published immediately on every todo/subagent change, otherwise
  at most every 0.5 s (`AgentSettings.progress_interval_s`), plus a final flush. Not stored in the events table;
  `GET /api/agents[/{id}]` and the WS hello include the latest `progress`. Reset on restart.
- `agent.completed` data gains `result` (raw final text). `Agent.summary` has any ship-report block stripped.

**Ship report.** In-place (ship) runs append to the Workspace section of the prompt: write a todo list and keep it
updated, use subagents for independent work, and end with a fenced `ship-report` JSON block
`{summary, fixed: [{title, detail, files, how_to_verify}], not_fixed: [{title, detail, blocker}], notes}`.
On completion it's parsed into `ShipState.report: ShipReport` (invalid/missing → `summary` = first ~400 chars of
the result, `notes` = ["No structured report: ..."]); `report.commits` = `git log --format='%h %s' <HEAD at start>..HEAD`.
- Pre-flight records `git status --porcelain` paths into `ShipState.preexisting_changes` and adds an `ok` step
  `workspace` listing them; non-empty → the prompt tells Claude not to revert them and to commit them only if its
  fix depends on them (and say so in notes).
- `ShipState.links`: `[{label: "Local", url: local_url}]` plus `{label: "Staging", url: staging_url}` when different
  (deduped), set at `ready_to_push` and after a successful push.

| POST | `/projects/{id}/ship/report/check` | `{section: "fixed"\|"not_fixed", index, checked}` | `ShipState` (persists, publishes `ship.updated`; 409 no report, 404 bad index, 422 bad section) |

**Chat messages** (persisted to chat history, published as `chat.message`, `role: "assistant"`, `provider: "system"`,
event `project_id` set): on `ready_to_push` / `checks_failed` a short summary (project, fixed count, not-fixed with
blockers, links, "Review then click **Push**" or the failed checks); after a successful push
"Pushed **<project>** to `<branch>`. Verify on <link>:" + `- [ ] title — how_to_verify` lines + "Not fixed:" with
blockers.

## Verify on staging (Chrome extension side panel)

The checklist lives in Chrome's **side panel** (browser UI, never injected into the site). Extension source: `extension/`
(MV3, plain JS, no build step; loaded once via chrome://extensions → Developer mode → Load unpacked).

Model changes:
- `ReportItem.verdict: "unchecked" | "fixed" | "needs_work"` (default "unchecked") and `ReportItem.note: str` (user's note).
  `checked` stays for back-compat and mirrors `verdict == "fixed"`.
- `ShipState.review: {total, fixed, needs_work, unchecked}` computed over `report.fixed` items.
- New attention kind `needs_work` (message "N items need work") while any item is needs_work and no follow-up run started since.

REST:
| POST | `/projects/{id}/ship/report/verdict` | `{section: "fixed"\|"not_fixed", index, verdict, note?}` | `ShipState` |
| GET | `/review/origins` | | `{origins: [{origin, project_id}]}` — every project's normalized review origins (`scheme://host[:port]`, localhost ≡ 127.0.0.1, default ports dropped) from `ship.links[].url`, `ship.local_url`, `staging_url`, `review_origins`. The extension matches tabs against this locally. |
| GET | `/review/match?origin=<scheme://host[:port]>` | | `{project_id, project_name, ship: ShipState}` or 404 — matches the origin against the same sources. `?url=` is still accepted but only its scheme+host+port is used. 422 without either. |
| POST | `/projects/{id}/ship/send-back` | `{note?}` | `{status: "started"\|"queued", agent_id?, position?, items: int}` — starts a follow-up Claude run (normal ship workflow, in place) whose prompt lists every needs_work item (title, original detail/files, how_to_verify, the user's note) + optional overall note. 409 if no needs_work items. Also posts a chat.message to the conversation that started the original run. |

`ProjectConfig.review_origins: list[str]` (optional) — extra origins (e.g. the real Vercel staging URL) that map to the project.
WS: everything rides on `ship.updated` (+ `project.updated` for attention). The extension connects to `ws://127.0.0.1:4200/ws`.
Promote dialog (UI) warns when review.needs_work > 0 or review.unchecked > 0 (doesn't block).

## Topic chats (ChatGPT-style folders, auto-sorting)

Every conversation belongs to a **topic**: a project id (`pantheon`, `racing-ai`, …), `general`, or a user-created custom
topic (`topic-<slug>`). The sidebar groups chats into topic folders. Users create custom topics themselves — TanayOS
never auto-creates topics.

Model changes:
- `Conversation.topic: str` (default "general"). Existing conversations are migrated once: topic = the project that
  most of its routed user messages targeted (ties/none → "general").
- `Topic {id, title, kind: "project"|"general"|"custom", color?, created_at}`; projects + general are implicit.
- `ChatMessage.moved: {from_conversation_id, to_conversation_id, topic, reason, confidence} | null` on the assistant reply
  when the exchange was filed into another chat. `ChatMessage.suggest_move: {topic, conversation_id?, label} | null` when
  TanayOS thinks it belongs elsewhere but isn't confident (UI shows a "Move to X" button; nothing moved).

Routing with sticky context (the follow-up fix):
- The current conversation's topic is the **default project**. A message that doesn't clearly name another project
  (by id/name/alias/@mention) is routed with `project = topic` (when the topic is a project). The LLM router gets a
  short system hint: "The current chat is about <Project>. Only pick a different project if the message clearly refers
  to it." Follow-up detection (yes / do it / …) keeps using the current conversation.
- `general` chats have no default project.

Placement (POST /api/chat, server side, after routing):
- target topic = decision.project if set else (current topic if it's custom/general) … general questions asked inside
  a project chat stay in that project chat (no move) unless they clearly name another project.
- Move only when the message **clearly** belongs to a different project topic: explicit project mention or rules
  confidence ≥ 0.85, or LLM with confidence ≥ 0.8 AND the project word/alias appears. Otherwise stay and set
  `suggest_move` if the LLM picked a different project.
- Destination = the most recently updated conversation in the target topic; create one ("<Project>") if none.
  The user message and the assistant reply are saved in the destination; `moved` is set on the reply.
- Agent completion/push summaries go to the conversation that started the run (unchanged) — which is now a topic chat.

REST:
| GET | `/topics` | | `Topic[]` (projects, general, custom; with `conversation_count`, `updated_at`) |
| POST | `/topics` | `{title}` | `Topic` (custom) |
| PATCH | `/topics/{id}` | `{title}` | custom only |
| DELETE | `/topics/{id}` | | custom only; its chats move to general |
| GET | `/conversations?topic=` | | as before, each with `topic` |
| POST | `/conversations` | `{title?, topic?}` | new chat in that topic |
| PATCH | `/conversations/{id}` | `{title?, topic?}` | rename / move whole chat |
| POST | `/chat/move` | `{message_ids: [...], to_conversation_id}` | moves those messages (Undo = move back; "Keep here" = no-op ack) → `{moved: n}` |

Implementation notes (backend):
- `POST /chat/move` also returns `removed_conversation_ids`: a chat that auto-filing created and that the move left
  empty (Undo) is deleted. Origins of runs started by moved messages follow them. 404 unknown destination, 422 empty ids.
- `DELETE /topics/{id}` → `{deleted, moved_to_general}`. PATCH/DELETE on a project/general topic → 400; unknown → 404.
  `POST/PATCH /conversations` with an unknown topic → 422.
- Inside a project chat, generic-word aliases of other projects ("dashboard", "sim", "lessons", … see
  `rules.GENERIC_ALIASES`) don't count as naming that project; ids, names and distinctive aliases do.
- Follow-ups never move. "yes / do it" right after a general-question aside resolves against the request before it.
- Unprompted summaries with no recorded origin go to the project's most recent topic chat.

## One chat per topic (supersedes "multiple chats per topic folder")

The user wants exactly ONE chat per topic: each project, General, and each custom topic has a single, long-running
conversation. No "new chat inside a folder".

- Canonical conversation id per topic: `chat-<topic-id>` (e.g. `chat-pantheon`, `chat-general`, `chat-topic-habit-tracker`).
  It is created on demand. `GET /api/topics` includes `conversation_id` for each topic.
- Migration (idempotent, guarded by a meta row; DB is backed up before): for every topic, move all messages from all
  of its conversations into the canonical one (keep created_at order), re-point chat_origins / task / agent links, then
  delete the emptied conversations. Titles: canonical chat title = topic title.
- `POST /api/conversations {topic}` returns the topic's canonical chat (never creates a second one). Creating a custom
  topic (`POST /api/topics`) creates its single chat.
- `DELETE /api/conversations/{id}` on a canonical chat → 400; instead `POST /api/conversations/{id}/clear` deletes its
  messages (keeps the chat). Deleting a custom topic deletes its chat after moving messages to General? → No: deleting a
  custom topic asks the UI to confirm; its messages are deleted with it (UI confirm says so).
- Auto-move destination = the target topic's canonical chat. `chat.message` / `moved` unchanged otherwise.
- History is long: `GET /api/chat/history?conversation_id=…&limit=50&before=<message id or ISO ts>` returns the page of
  messages before that point (newest page by default), plus `has_more`. Router/follow-up history keeps reading the last
  few messages only.

Implementation notes (backend, one chat per topic):
- Migration `one_chat_per_topic_v1` (meta row) runs at startup after `topics_v1`; it copies the DB to
  `tanayos.db.bak-onechat-<ts>` first when anything needs merging. Merged ids are kept in `conversation_aliases`
  (old_id → chat-<topic>): every endpoint taking a conversation id (POST /chat, /chat/history, /chat/move,
  /conversations/{id}[/clear]) resolves them. `"default"` with no alias → `chat-general`. POST /chat with an unknown id →
  `chat-general` (never a stray chat); GET on an unknown id → 404 (`chat-<existing topic>` is created on demand).
- `Conversation` gains `canonical: bool`. `GET /topics` ensures every topic's chat exists and returns
  `conversation_id`, `conversation_count`, `message_count`, `updated_at`, `last_message_at` (newest message's created_at).
- `GET /chat/history`: without `before`/`paged` → legacy `ChatMessage[]` (newest `limit`, default 100; headers
  `X-Has-More`, `X-Conversation-Id`). With `before=<msg id | ISO ts>` or `paged=1` → `{conversation_id, messages, has_more}`
  (default limit 50, oldest first). Bad `before` → 422.
- `POST /conversations {topic?, title?}` → the topic's chat (title ignored; unknown topic 422).
  `PATCH /conversations/{canonical}`: `topic` change → 400; `title` renames a custom topic (and its chat), 400 for
  project/General chats. `DELETE /conversations/{canonical}` → 400. `POST /conversations/{id}/clear` →
  `{...Conversation, cleared: n}` (origins kept, so running agents still report there).
- `DELETE /topics/{custom}` → `{deleted, deleted_conversation_id, deleted_messages, moved_to_general: 0}`.
  `POST /chat/move` also returns `to_conversation_id` (resolved); canonical chats are never removed by a move.
- Auto-move / `suggest_move.conversation_id` = `chat-<target>`. Ship/agent summaries with no recorded origin go to
  `chat-<project>`.
