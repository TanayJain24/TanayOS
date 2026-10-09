"""Env-driven settings for the agent manager. Everything has a safe default."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

# Tools Claude Code may use without asking. acceptEdits already auto-approves file edits inside
# the working directory; this list additionally pre-approves read/search tools and a set of
# test/build/inspection shell commands. Anything else (e.g. `git push`, `rm -rf`, `curl`) is NOT
# pre-approved and — because nobody can answer a prompt in print mode — gets denied.
DEFAULT_ALLOWED_TOOLS: list[str] = [
    "Read", "Edit", "MultiEdit", "Write", "Glob", "Grep", "LS", "NotebookEdit", "TodoWrite",
    # newer Claude Code plans with Task* tools instead of TodoWrite (the user watches it as a progress bar)
    "TaskCreate", "TaskUpdate", "TaskList", "TaskGet",
    # subagents: one session per folder, but it may fan out its own helpers
    "Agent", "Task",
    # your Claude Code skills (~/.claude/skills, plugins, claude.ai skills)
    "Skill",
    # tests / builds / package scripts
    "Bash(npm run *)", "Bash(npm test *)", "Bash(npm install *)", "Bash(npx *)",
    "Bash(pnpm *)", "Bash(yarn *)", "Bash(node *)", "Bash(tsc *)",
    "Bash(pytest *)", "Bash(python -m pytest *)", "Bash(python3 -m pytest *)",
    "Bash(python *)", "Bash(python3 *)", "Bash(pip install *)", "Bash(uv *)",
    "Bash(make *)", "Bash(cmake *)", "Bash(cargo *)", "Bash(go *)",
    # read-only inspection
    "Bash(ls *)", "Bash(cat *)", "Bash(head *)", "Bash(tail *)", "Bash(wc *)", "Bash(find *)",
    "Bash(grep *)", "Bash(rg *)", "Bash(mkdir *)", "Bash(touch *)",
    # local git on the agent's own branch (never push)
    "Bash(git status *)", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)",
    "Bash(git add *)", "Bash(git commit *)",
]

FORBIDDEN_FLAGS = {"--dangerously-skip-permissions", "--allow-dangerously-skip-permissions"}


def _split_tools(raw: str) -> list[str]:
    """Split a comma/newline-separated tool list, respecting parentheses (so
    `Bash(npm run *), Read` -> ["Bash(npm run *)", "Read"])."""
    out, cur, depth = [], "", 0
    for ch in raw:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch in ",\n" and depth == 0:
            if cur.strip():
                out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


@dataclass
class AgentSettings:
    claude_bin: str = "claude"
    permission_mode: str = "acceptEdits"
    allowed_tools: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_TOOLS))
    # "none" => anything that would prompt is auto-denied instead of hanging (only passed if the
    # installed CLI supports --permission-prompts). Empty string disables the flag.
    permission_prompts: str = "none"
    model: str | None = None
    extra_args: list[str] = field(default_factory=list)
    git_bin: str = "git"
    buffer_chunks: int = 5000
    result_grace_s: float = 8.0  # after Claude's final result, wait this long for exit, then end it
    progress_interval_s: float = 0.5  # agent.progress throttle (todo/subagent changes publish immediately)
    stop_grace_s: float = 5.0
    cols: int = 120
    rows: int = 40

    @classmethod
    def from_env(cls) -> "AgentSettings":
        s = cls()
        s.claude_bin = os.environ.get("CLAUDE_BIN") or "claude"
        s.permission_mode = os.environ.get("CLAUDE_PERMISSION_MODE") or "acceptEdits"
        if s.permission_mode == "bypassPermissions":
            raise ValueError("CLAUDE_PERMISSION_MODE=bypassPermissions is not allowed in TanayOS")
        raw = os.environ.get("CLAUDE_ALLOWED_TOOLS")
        if raw is not None and raw.strip():
            s.allowed_tools = _split_tools(raw)
        s.permission_prompts = os.environ.get("CLAUDE_PERMISSION_PROMPTS", "none")
        s.model = os.environ.get("CLAUDE_MODEL") or None
        extra = os.environ.get("CLAUDE_EXTRA_ARGS", "").split()
        bad = [a for a in extra if a in FORBIDDEN_FLAGS or a.startswith("--dangerously")]
        if bad:
            raise ValueError(f"refusing dangerous Claude flags: {bad}")
        s.extra_args = extra
        s.git_bin = os.environ.get("GIT_BIN") or "git"
        return s


def slugify(text: str, max_len: int = 32) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    s = s[:max_len].rstrip("-")
    return s or "task"
