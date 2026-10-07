# tanayos_agents — agent manager + Claude usage monitor

Library imported in-process by the orchestrator. Stdlib only (pty/os/asyncio/subprocess) on top of `tanayos_core`.

```bash
.venv/bin/pip install -e services/agent-manager
.venv/bin/python -m pytest services/agent-manager/tests -q
```

## API

```python
from tanayos_agents import build_agent_manager, build_claude_usage_monitor

mgr = build_agent_manager(bus, data_dir)            # tanayos_core AgentManager protocol
agent = await mgr.start(project=cfg, prompt="...", task_id=None, skill_context="...", use_worktree=True)
await mgr.stop(id); await mgr.restart(id); await mgr.send_input(id, "y\r")
mgr.get(id); mgr.list(); mgr.output(id, since=0); await mgr.diff(id)
# extras
mgr.output_page(id, since) -> (chunks, next_seq)      # use for GET /agents/{id}/output
await mgr.cleanup_worktree(id, force=False, delete_branch=False)
await mgr.shutdown()                                  # stop all running agents (lifespan shutdown)

mon = build_claude_usage_monitor(settings)            # settings: None | dict | object
await mon.snapshot(); await mon.run(bus, interval_s=60); await mon.calibration()
```

Errors: `start()` raises `FileNotFoundError` (bad project path), `AgentConflictError` (an active agent
already runs in that directory), `GitError` (worktree creation failed). `stop/restart/send_input/diff`
raise `KeyError` for unknown ids and `AgentError` for invalid state.

## Worktrees

If the project path is a git repo and `use_worktree=True`, each agent gets its own worktree:

- branch `<slug-of-prompt>` (plain, e.g. `fix-reward-bug`; `-2`, `-3` on collision) from the repo's current `HEAD`
- path `<parent-of-repo>/<repo-name>-wt/<branch>` (outside the repo). Nothing TanayOS-branded lands in the repo.

Worktrees are opt-in: projects default to `ship.use_worktree: false` (in place, one session per folder).

Non-git projects (or `use_worktree=False`) run in the project path directly; a second active agent in the
same directory is refused. Worktrees are never auto-deleted. `cleanup_worktree()` only works for finished
agents, only for worktrees TanayOS created (recorded in `data/agents/state.json`, and git must still list the path as a
linked worktree on the recorded branch),
refuses dirty worktrees unless `force=True`, and keeps the branch unless `delete_branch=True`.
Written for git 2.15 (no `worktree remove`: we `rm -rf` + `git worktree prune`; branch via `rev-parse --abbrev-ref`).

`diff()` = `git diff <base-sha>` in the worktree (agent commits + uncommitted edits) + untracked file list.

## How Claude Code is launched

```
claude -p --output-format stream-json --verbose --permission-mode acceptEdits \
       [--permission-prompts none] [--model M] [CLAUDE_EXTRA_ARGS] --allowedTools <tools...> -- "<prompt>"
```

- Runs in a PTY (`pty.openpty`, 120x40, `TERM=xterm-256color`) in its own process group, cwd = worktree.
- Print mode runs to completion. stream-json lines are rendered into ANSI/CRLF text
  (`> Reading file X`, `> Editing Y`, `> Running: cmd`, `⎿` result summaries, final `✓ Done (turns, time, $cost)`)
  and published as `agent.output {chunk, seq}`; kept in a 5000-chunk ring buffer and appended to
  `data/agents/<id>.log`. The raw stream is kept in `data/agents/<id>.raw.jsonl`.
- With `skill_context`, the prompt is `## Project context and skills` + `## Workspace` (branch, "do not push") + `## Task`.
- Events: `agent.status` (STARTING → RUNNING → COMPLETED/FAILED/STOPPED, with `exit_code`), `agent.started`
  (pid, cwd, branch, command), `agent.completed` (`summary` = stream-json `result` text, `total_cost_usd`,
  `usage`, `num_turns`, `duration_ms`, `session_id`), `agent.failed` (`exit_code`, `error`).
- `stop()`: SIGTERM to the process group, SIGKILL after 5 s → STOPPED. `restart()`: new run, same agent id/worktree/prompt.
- State is in `data/agents/state.json`. On startup, agents that were RUNNING are marked STOPPED (no reattach);
  the log tail is replayed into the buffer.

### Permission choice

- `--permission-mode acceptEdits` (env `CLAUDE_PERMISSION_MODE`): file edits inside the worktree are auto-approved,
  which is what a coding agent needs; everything else must be on the allow-list.
- `--allowedTools` (env `CLAUDE_ALLOWED_TOOLS`, comma-separated, parens-aware): Read/Edit/Write/Glob/Grep/etc.,
  plus Bash only for tests/builds/package scripts (`npm run *`, `npx *`, `pytest *`, `python *`, `make *`, `cargo *`, …),
  read-only inspection (`ls`, `cat`, `grep`, …) and local git (`status/diff/log/show/add/commit`). Not `git push`,
  not `rm`, not `curl`. See `config.py:DEFAULT_ALLOWED_TOOLS`.
- `--permission-prompts none` (env `CLAUDE_PERMISSION_PROMPTS`, only passed if `claude --help` advertises it):
  nobody can answer a prompt in print mode, so anything not pre-approved is denied instead of hanging.
  Denials are shown in the output and counted in `agent.completed.permission_denials`.
- `--dangerously-skip-permissions` / `bypassPermissions` are never used; `from_env()` rejects them.
- `send_input()` writes raw bytes to the PTY (include `\r` for Enter). Claude in `-p` mode doesn't read stdin,
  so it's mostly useful for Ctrl-C (`\x03`) or subprocess prompts.

Env: `CLAUDE_BIN` (default `claude`, falls back to `~/.local/bin/claude`), `CLAUDE_PERMISSION_MODE`,
`CLAUDE_ALLOWED_TOOLS`, `CLAUDE_PERMISSION_PROMPTS`, `CLAUDE_MODEL`, `CLAUDE_EXTRA_ARGS` (e.g. `--strict-mcp-config`), `GIT_BIN`.

## Claude usage monitor

Read-only, incremental scan of `~/.claude/projects/**/*.jsonl` (incl. `subagents/`), only files modified in the
last 7 days; per-file byte offsets so re-scans read only appended complete lines (~0.5 s cold, ~10 ms warm).
Assistant entries are deduped by `(message.id, requestId)`.

- Windows: rolling 5h and 7d. `weighted_tokens = input + output + cache_creation` (cache reads excluded).
- Limits: `CLAUDE_LIMIT_5H_TOKENS`, `CLAUDE_LIMIT_7D_TOKENS` (self-calibrated estimates — Anthropic doesn't publish them).
- Levels: ok < 60% ≤ warn < 80% ≤ high < 95% ≤ critical. `resets_at` = oldest in-window message + window length.
- `by_project`: 5h weighted tokens keyed by project id when `settings.projects` is given (worktree cwds map to
  their project), else by cwd. `active_sessions`: sessions with activity in the last 10 minutes.
- `run(bus)`: publishes `usage.claude` every interval; on an upward level crossing publishes
  `usage.warning {level, window, percent, message}` and a macOS notification (`osascript`; `TANAYOS_NOTIFY=0`
  disables). Each level fires once per window until the level drops.
- `calibration()` returns the peak rolling-5h total and 7-day total, to pick limits.
