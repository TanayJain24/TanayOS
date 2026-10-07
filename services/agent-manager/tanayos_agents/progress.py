"""Derive live AgentProgress (todo plan, subagents, current activity) from Claude Code stream-json.

Shapes handled (all defensively; unknown fields are ignored):
- TodoWrite tool_use: input {todos: [{content, status, activeForm?}]} -> replaces the plan.
- TaskCreate / TaskUpdate (newer Claude Code task tools): TaskCreate input {subject, description?, activeForm?}
  adds a pending item; its tool_result names the id ("Task #3 created ..." or tool_use_result.task.id);
  TaskUpdate input {taskId, status?, subject?} updates it ("deleted" removes it).
- Agent / Task tool_use in the main session (parent_tool_use_id null) -> a running subagent; the matching
  tool_result marks it completed (is_error -> failed). Background launches (run_in_background) stay
  running until a system event names the tool_use_id with a final status, or the session result arrives.
- Messages from inside a subagent (parent_tool_use_id set) only count toward tool_calls/current.
"""
from __future__ import annotations

import json
import re
from typing import Any

from tanayos_core.models import AgentProgress, SubagentInfo, TodoItem, now

SUBAGENT_TOOLS = {"Agent", "Task"}
TODO_STATUSES = {"pending", "in_progress", "completed"}
_TASK_ID = re.compile(r"#\s*(\w+)")

NONE, MINOR, MAJOR = 0, 1, 2  # change levels returned by feed()


def _short(s: Any, n: int = 100) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _rel(path: Any, cwd: str | None) -> str:
    p = str(path or "")
    if cwd and p.startswith(cwd.rstrip("/") + "/"):
        return p[len(cwd.rstrip("/")) + 1:]
    return p


def activity_text(name: str, inp: dict, cwd: str | None = None) -> str:
    inp = inp if isinstance(inp, dict) else {}
    path = _rel(inp.get("file_path") or inp.get("notebook_path") or inp.get("path"), cwd)
    if name == "Read":
        return f"Reading {path}".strip()
    if name in ("Edit", "MultiEdit", "NotebookEdit"):
        return f"Editing {path}".strip()
    if name == "Write":
        return f"Writing {path}".strip()
    if name == "Bash":
        return _short(inp.get("description") or f"Running: {inp.get('command', '')}")
    if name in ("Grep", "Glob"):
        return _short(f"Searching for {inp.get('pattern', '')}")
    if name in SUBAGENT_TOOLS:
        return _short(f"Subagent: {_subagent_desc(inp)}")
    if name in ("WebFetch", "WebSearch"):
        return _short(f"{name} {inp.get('url') or inp.get('query') or ''}")
    if name in ("TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet"):
        return "Updating the plan"
    return name


def _subagent_desc(inp: dict) -> str:
    d = inp.get("description")
    if isinstance(d, str) and d.strip():
        return _short(d, 120)
    p = inp.get("prompt")
    if isinstance(p, str) and p.strip():
        return _short(p.strip().splitlines()[0], 120)
    return _short(inp.get("subagent_type") or "subagent", 120)


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


class ProgressTracker:
    def __init__(self, progress: AgentProgress | None = None) -> None:
        self.progress = progress or AgentProgress()
        self.cwd: str | None = None
        self._activity: str | None = None
        self._pending_creates: dict[str, int] = {}  # TaskCreate tool_use id -> todo index
        self._task_ids: list[str | None] = [None] * len(self.progress.todos)
        self._background: set[str] = set()  # subagent tool_use ids launched with run_in_background

    # ------------------------------------------------------------------ feeding
    def feed_line(self, line: str) -> int:
        s = line.strip()
        if not s.startswith("{"):
            return NONE
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            return NONE
        return self.feed(ev) if isinstance(ev, dict) else NONE

    def feed(self, ev: dict) -> int:
        try:
            return self._feed(ev)
        except Exception:  # never let a weird line break the agent pump
            return NONE

    def _feed(self, ev: dict) -> int:
        t = ev.get("type")
        if t == "system":
            if ev.get("subtype") == "init":
                self.cwd = ev.get("cwd") or None
                return NONE
            return self._system(ev)
        if t == "result":
            return self.finish("failed" if ev.get("is_error") else "completed")
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
        content = msg.get("content")
        if not isinstance(content, list):
            return NONE
        nested = bool(ev.get("parent_tool_use_id"))
        level = NONE
        if t == "assistant":
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    level = max(level, self._tool_use(b, nested))
        elif t == "user":
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    level = max(level, self._tool_result(b, ev, nested))
        return level

    def _tool_use(self, b: dict, nested: bool) -> int:
        name = str(b.get("name") or "")
        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
        tid = str(b.get("id") or "")
        p = self.progress
        p.tool_calls += 1
        self._activity = activity_text(name, inp, self.cwd)
        level = MINOR
        if nested:
            pass  # a subagent's own calls: activity only, never top-level plan/subagents
        elif name == "TodoWrite" and isinstance(inp.get("todos"), list):
            p.todos = [self._todo(x) for x in inp["todos"] if isinstance(x, (dict, str))]
            self._task_ids = [None] * len(p.todos)
            level = MAJOR
        elif name == "TaskCreate":
            subject = inp.get("subject") or inp.get("content") or inp.get("description") or "Task"
            p.todos.append(TodoItem(content=_short(subject, 200)))
            self._task_ids.append(None)
            self._pending_creates[tid] = len(p.todos) - 1
            level = MAJOR
        elif name == "TaskUpdate":
            level = MAJOR if self._task_update(inp) else MINOR
        elif name in SUBAGENT_TOOLS and tid and not any(s.id == tid for s in p.subagents):
            p.subagents.append(SubagentInfo(id=tid, description=_subagent_desc(inp), started_at=now()))
            if inp.get("run_in_background"):
                self._background.add(tid)
            level = MAJOR
        self._recompute()
        return level

    def _tool_result(self, b: dict, ev: dict, nested: bool) -> int:
        tid = str(b.get("tool_use_id") or "")
        if nested or not tid:
            return NONE
        if tid in self._pending_creates:
            idx = self._pending_creates.pop(tid)
            if idx < len(self._task_ids):
                self._task_ids[idx] = self._created_id(b, ev) or str(idx + 1)
            return NONE
        sub = next((s for s in self.progress.subagents if s.id == tid), None)
        if sub is None or sub.status != "running":
            return NONE
        if b.get("is_error"):
            sub.status = "failed"
        elif tid in self._background:
            return NONE  # launched in the background; finishes later
        else:
            sub.status = "completed"
        sub.finished_at = now()
        self._recompute()
        return MAJOR

    def _system(self, ev: dict) -> int:
        """Background subagent notifications (shape varies by version): any system event that names a
        known subagent tool_use_id together with a final status."""
        tid = ev.get("tool_use_id") or ev.get("parent_tool_use_id")
        status = str(ev.get("status") or ev.get("state") or "").lower()
        if not tid:
            return NONE
        sub = next((s for s in self.progress.subagents if s.id == tid), None)
        if sub is None or sub.status != "running":
            return NONE
        if status in ("completed", "complete", "success", "succeeded", "done", "finished"):
            sub.status = "completed"
        elif status in ("failed", "error", "errored", "killed", "stopped", "cancelled", "canceled"):
            sub.status = "failed"
        else:
            return NONE
        sub.finished_at = now()
        self._recompute()
        return MAJOR

    def finish(self, status: str = "completed") -> int:
        """Session ended: nothing can still be running."""
        changed = False
        for s in self.progress.subagents:
            if s.status == "running":
                s.status = status  # type: ignore[assignment]
                s.finished_at = now()
                changed = True
        self._recompute()
        return MAJOR if changed else NONE

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _todo(x: Any) -> TodoItem:
        if isinstance(x, str):
            return TodoItem(content=_short(x, 200))
        status = str(x.get("status") or "pending").lower()
        content = x.get("content") or x.get("subject") or x.get("activeForm") or ""
        return TodoItem(content=_short(content, 200), status=status if status in TODO_STATUSES else "pending")

    @staticmethod
    def _created_id(b: dict, ev: dict) -> str | None:
        tur = ev.get("tool_use_result")
        if isinstance(tur, dict):
            task = tur.get("task") if isinstance(tur.get("task"), dict) else tur
            for k in ("id", "taskId", "task_id"):
                if task.get(k) is not None:
                    return str(task[k])
        m = _TASK_ID.search(_result_text(b.get("content")))
        return m.group(1) if m else None

    def _task_update(self, inp: dict) -> bool:
        tid = inp.get("taskId") if inp.get("taskId") is not None else inp.get("task_id", inp.get("id"))
        if tid is None:
            return False
        tid = str(tid)
        p = self.progress
        idx = next((i for i, x in enumerate(self._task_ids) if x == tid), None)
        if idx is None and tid.isdigit() and 0 < int(tid) <= len(p.todos) and self._task_ids[int(tid) - 1] is None:
            idx = int(tid) - 1  # ids are sequential from 1 when we missed the create result
        if idx is None:
            return False
        status = str(inp.get("status") or "").lower()
        if status == "deleted":
            del p.todos[idx]
            del self._task_ids[idx]
            return True
        if status in TODO_STATUSES:
            p.todos[idx].status = status  # type: ignore[assignment]
        if inp.get("subject"):
            p.todos[idx].content = _short(inp["subject"], 200)
        return True

    def _recompute(self) -> None:
        p = self.progress
        p.total = len(p.todos)
        p.done = sum(1 for t in p.todos if t.status == "completed")
        p.percent = round(100.0 * p.done / p.total, 1) if p.total else None
        cur = next((t.content for t in p.todos if t.status == "in_progress"), None)
        p.current = cur or self._activity


__all__ = ["ProgressTracker", "activity_text", "NONE", "MINOR", "MAJOR"]
