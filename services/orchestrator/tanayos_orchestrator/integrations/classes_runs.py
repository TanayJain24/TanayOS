"""Claude Code runs in a class folder ("write a script for CS373 hw2").

A class with a folder is treated like a project for coding requests, following the ship rules:
- in place (no worktree), ONE session per folder: a second request queues and starts when the folder frees up;
- external-session check: if the user has Claude open in that folder (VS Code / terminal) nothing starts;
- nothing is ever pushed or submitted — the agent is told so, and TanayOS has no push button for classes;
- the class CLAUDE.md + directions + context reach the agent through `classes.context()` (state.start_agent).
Completion summaries are posted to the chat that started the run (the class chat).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path

from tanayos_core.models import ChatMessage, Event, ProjectConfig, RouterDecision, ShipConfig, Task

from . import classes_store as store

log = logging.getLogger("tanayos.integrations.classes")

_ACTIVE = ("QUEUED", "STARTING", "RUNNING", "WAITING")
CONFIRM_PREFIX = "Start Claude in "  # suggested_command: "Start Claude in class-cs373: <prompt>"

WORKSPACE_NOTE = (
    "## Working in a class folder ({label})\n"
    "This is the student's coursework folder for {label}, not a software project.\n"
    "- Work in place in this folder. Follow the class directions and CLAUDE.md in your context (and any CLAUDE.md in "
    "the folder).\n"
    "- Never `git push`, publish, upload or submit anything (Gradescope, Brightspace, email). If something should be "
    "pushed or submitted, stop and say so in your summary; the student does it.\n"
    "- Don't delete or overwrite the student's existing files unless the request asks for it; prefer new files.\n"
    "- End with a short summary: files created/changed and how to run them."
)


@dataclass
class _Queued:
    prompt: str
    conversation_id: str
    title: str


@dataclass
class _ClassRuns:
    queue: list[_Queued] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_runs: dict[str, _ClassRuns] = {}


def _state(class_id: str) -> _ClassRuns:
    return _runs.setdefault(class_id, _ClassRuns())


def project_config(info: store.ClassInfo) -> ProjectConfig:
    """An ad-hoc config for the agent manager (classes aren't projects: never in projects/, never pushed)."""
    return ProjectConfig(id=info.id, name=info.display, path=str(Path(info.folder or ".").expanduser()),
                         description=f"Class folder for {info.title}", skills=[],
                         ship=ShipConfig(use_worktree=False))


def _reply(conversation_id: str, content: str, decision: RouterDecision | None, **kw) -> ChatMessage:
    kw.setdefault("provider", "system")
    return ChatMessage(conversation_id=conversation_id, role="assistant", content=content, route=decision, **kw)


def busy_agent(orch, info: store.ClassInfo):
    """A TanayOS agent already working in the class folder (one session per folder)."""
    try:
        folder = Path(info.folder or "").expanduser().resolve()
    except OSError:
        return None
    for a in orch.list_agents(active=True):
        if a.status.value not in _ACTIVE:
            continue
        if a.project_id == info.id:
            return a
        try:
            if a.working_directory and Path(a.working_directory).resolve() == folder:
                return a
        except OSError:
            continue
    return None


def external_sessions(orch, info: store.ClassInfo) -> list:
    """Claude sessions the user opened in the class folder themselves (TanayOS's own agents excluded)."""
    try:
        return orch.ship._external_claude(Path(info.folder or "").expanduser().resolve())
    except Exception as exc:  # no ship manager / ps unavailable: don't block on the check
        log.debug("external session check unavailable: %r", exc)
        return []


async def run(orch, info: store.ClassInfo, prompt: str, conversation_id: str, decision: RouterDecision | None,
              *, title: str | None = None) -> ChatMessage:
    """Start (or queue) Claude in the class folder. Returns the chat reply."""
    label = info.display
    if not orch.settings.claude_enabled:
        return _reply(
            conversation_id,
            "Claude is disconnected and coding-agent launches are disabled in TanayOS.",
            decision,
        )
    if not info.folder or not info.folder_exists:
        return _reply(conversation_id,
                      f"**{label}** has no folder yet, so I can't start Claude for it. Set one in "
                      "**Class settings → Folder** and ask again.", decision)
    title = (title or prompt.strip().splitlines()[0] if prompt.strip() else "Class task")[:120]
    st = _state(info.id)
    async with st.lock:
        ext = external_sessions(orch, info)
        if ext:
            when = f" (open since {ext[0].started})" if getattr(ext[0], "started", None) else ""
            return _reply(conversation_id,
                          f"Can't do it right now: another Claude instance is already running in the **{label}** "
                          f"folder{when}. Close that session (or wait for it to finish), then try again.", decision)
        busy = busy_agent(orch, info)
        if busy is not None:
            st.queue.append(_Queued(prompt=prompt, conversation_id=conversation_id, title=title))
            return _reply(conversation_id,
                          f"Claude is already working in the **{label}** folder (agent `{busy.id}`), so **{title}** is "
                          f"queued at position {len(st.queue)}. It starts automatically when the folder frees up.",
                          decision)
        return await _start(orch, info, prompt, conversation_id, decision, title)


async def _start(orch, info: store.ClassInfo, prompt: str, conversation_id: str, decision: RouterDecision | None,
                 title: str) -> ChatMessage:
    label = info.display
    task = await orch.create_task(Task(project_id=info.id, title=title, description=prompt))
    orch.db.set_origin(task.id, conversation_id)
    try:
        agent = await orch.start_agent(project_config(info), prompt, task_id=task.id, skills=[], use_worktree=False,
                                       workspace_note=WORKSPACE_NOTE.format(label=label))
    except Exception as exc:
        unavailable = type(exc).__name__ == "AgentManagerUnavailable"
        if not unavailable:
            log.exception("class agent start failed")
            try:
                await orch.update_task(task, {"status": "FAILED"})
            except Exception:
                pass
        return _reply(conversation_id,
                      f"Created task **{task.title}** (`{task.id}`) for **{label}**, but couldn't start Claude: "
                      f"{exc}" + (" It stays in TODO." if unavailable else ""), decision)
    orch.db.set_origin(agent.id, conversation_id)
    return _reply(conversation_id,
                  f"Started Claude Code agent `{agent.id}` in the **{label}** folder (`{info.folder}`) for "
                  f"**{task.title}** (`{task.id}`), with the class CLAUDE.md and directions. Follow it in the terminal "
                  "panel. Nothing gets pushed or submitted.",
                  decision, provider="claude_code", agent_id=agent.id)


async def on_event(orch, e: Event) -> None:
    """Agent finished in a class folder -> post a summary to the chat that started it, then start the next queued
    request for that folder."""
    if e.type not in ("agent.completed", "agent.failed", "agent.status") or not e.agent_id:
        return
    pid = e.project_id
    if not pid:
        a = orch.get_agent(e.agent_id)
        pid = a.project_id if a else None
    if not pid or not pid.startswith(store.CLASS_PREFIX):
        return
    if e.type == "agent.status" and str(e.data.get("status", "")).upper() not in ("COMPLETED", "FAILED", "STOPPED"):
        return
    info = store.get_class(orch, pid)
    if info is None:
        return
    if e.type in ("agent.completed", "agent.failed"):
        a = orch.get_agent(e.agent_id)
        summary = (e.data.get("summary") or e.data.get("error") or (a.summary if a else "") or "").strip()
        if len(summary) > 1500:
            summary = summary[:1500].rstrip() + "…"
        ok = e.type == "agent.completed"
        head = (f"Claude finished in the **{info.display}** folder." if ok
                else f"Claude stopped with an error in the **{info.display}** folder.")
        body = head + (f"\n\n{summary}" if summary else "") + "\n\nNothing was pushed or submitted."
        task_id = a.task_id if a else None
        conv = orch.db.origin_conversation(e.agent_id, task_id, topic=info.id) or info.conversation_id
        m = ChatMessage(conversation_id=conv, role="assistant", content=body, provider="system", agent_id=e.agent_id)
        try:
            orch.db.save_chat(m)
            await orch.bus.publish(Event(type="chat.message", agent_id=e.agent_id, data=m.model_dump(mode="json")))
        except Exception as exc:
            log.error("could not post class agent summary: %r", exc)
    await drain(orch, info)


async def drain(orch, info: store.ClassInfo) -> ChatMessage | None:
    st = _state(info.id)
    async with st.lock:
        if not st.queue or busy_agent(orch, info) is not None or external_sessions(orch, info):
            return None
        item = st.queue.pop(0)
        reply = await _start(orch, info, item.prompt, item.conversation_id, None, item.title)
    try:
        orch.db.save_chat(reply)
        await orch.bus.publish(Event(type="chat.message", agent_id=reply.agent_id, data=reply.model_dump(mode="json")))
    except Exception as exc:
        log.error("could not post queued class run: %r", exc)
    return reply


def queued(class_id: str) -> int:
    return len(_runs.get(class_id, _ClassRuns()).queue)
