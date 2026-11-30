# TanayOS

My personal AI command center. One chat window, running on my own laptop, that knows about all my projects
and can start coding agents on any of them, answer questions, read my email and calendar, and tell me
what's blocked. It runs on free model tiers wherever possible.

![TanayOS chat](docs/images/chat.png)

<sub>Screenshots use the built-in demo data (`?mock=1`), not my real projects or inbox.</sub>

## Why I built it

I had four or five projects going at once (a startup, two racing sims, Purdue ROV, classes) and was constantly
switching between terminals, Claude Code sessions, Codex, ChatGPT, Gmail and a to-do app. I wanted one place
where I could type "the 3d race mode broke, fix it" and have the right agent start in the right folder,
and then see every agent's progress without babysitting it.

The other constraint was cost. I'm a student, so most of the routing and simple work goes through free tiers
(Gemini Flash, Groq, Mistral) and a local model, and the paid agents only get the jobs that actually need them.

## How a message gets handled

Every message goes through a router first:

1. **Rules come first.** Slash commands, obvious status questions ("what's running?") and anything dangerous
   are handled deterministically, without an LLM. "Delete the prod DB in Pantheon" never gets to a model.
   It's refused, and you'd have to start that agent explicitly with `/start`.
2. **Gemini Flash classifies everything else.** It decides the intent (coding task, question, system query),
   which project it's about, and which skills/context to load.
3. **If Gemini is down or rate-limited, a local Qwen model takes over** through Ollama, so routing never just stops.
   API keys are pooled, and a 429 rotates to the next key before it ever shows up as an error.

Then the work goes to whichever executor fits:

| Request | Who handles it |
|---|---|
| "Fix the login bug in Pantheon" | free-stack executor (Gemini Flash / Groq Llama 70B / Codestral) |
| "Refactor auth across the services #codex" | Codex CLI, running in that project's folder |
| big multi-file work | a Claude Code agent with a live terminal you can watch |
| "What's blocked?" | system state, no LLM at all |
| "What's the derivative of x² sin x?" | Gemini, falling back to local Qwen |
| a photo of homework | Gemini vision → local `qwen2.5vl` → "open in ChatGPT" handoff |

![Agents](docs/images/agents.png)

## Agent safety

I'm letting AI write code in real repos, including one with real users, so this part got a lot of thought:

- Agents work in place in the project folder. No surprise branches or worktrees, and nothing named TanayOS ever ends up in a repo.
- Nothing gets pushed until I click Push. Projects can have a staging step: push to staging, verify it, then a separate "promote to production" button that only fast-forwards.
- `bypassPermissions` mode for Claude is refused outright.
- Every agent ends with a ship report: what it fixed, what it didn't, and questions it needs answered.

## Other stuff it does

- **Project orbit.** Every project is a planet, and the ones that need me glow.
- **Integrations.** Gmail triage, Google Calendar (with a find-a-time tool), Todoist, deploy status from GitHub/Vercel, a morning briefing.
- **Usage tracking.** It reads Claude Code's local logs so I can see how much of my 5-hour window I've burned and on which project.
- **Papers.** Drop in a research paper, get a summary pitched at my level for that topic, and ask questions about it.
- **Doctor.** A health check for everything above (is Ollama up, are keys valid, are dev servers alive).
- A **Textual terminal UI** (`tanayos`) and a Chrome extension, for when I don't want the browser tab.

![Project orbit](docs/images/orbit.png)

## Running it

```bash
# one-time
brew install ollama && brew services start ollama
ollama pull qwen2.5
ollama pull qwen2.5vl:7b        # optional, local vision fallback
cp .env.example .env            # add free keys: GEMINI_API_KEY_1, GROQ_API_KEY_1, MISTRAL_API_KEY_1
scripts/setup.sh

# every time
scripts/dev.sh                  # API on :4200, UI on :4100
tanayos                         # terminal UI
```

Open `http://127.0.0.1:4100/?mock=1` to click around with demo data and no keys.

Everything binds to `127.0.0.1`, so nothing is exposed to the network. To keep it running in the background (and restart on crash),
`scripts/service.sh install` sets up two macOS LaunchAgents. `scripts/service.sh status` / `logs` / `uninstall` do what they say.

**Adding a project:** drop a YAML file in `projects/` (copy one of the existing ones: path, aliases, dev/test commands, skills) and restart.
Per-project context for agents lives in `skills/<name>/skill.md`.

## Layout

```
apps/web/                 Next.js UI
services/orchestrator/    FastAPI + SQLite + event bus + WebSocket (the only server)
services/model-router/    the router: rules, Gemini, Ollama fallback, executors, terminal UI
services/agent-manager/   agent lifecycle + progress tracking
packages/py-core/         shared Pydantic models
packages/types/           TypeScript mirror of those models
projects/*.yaml           one config per project
skills/                   context injected into agents per project
extension/                Chrome extension
docs/CONTRACTS.md         API / WebSocket / chat-flow contract
```

## Tests

`scripts/test.sh` runs the Python suites (~540 tests across the three services). `cd apps/web && npx tsc --noEmit` for the UI.

## What's next

- A Neo4j graph of projects, files and decisions so agents get better context
- Playwright checks on staging before anything gets promoted
- A macOS menu bar app

## License

MIT
