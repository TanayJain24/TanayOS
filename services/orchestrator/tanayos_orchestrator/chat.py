"""Chat flow per docs/CONTRACTS.md:
1. slash commands (deterministic) 2. router.route() 3. dispatch by intent 4. persist + publish chat.message.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from tanayos_core.models import (
    Agent,
    ChatMessage,
    ChatRequest,
    Event,
    Project,
    ProjectConfig,
    RouterDecision,
    Task,
    now,
)

from . import fallbacks
from .db import start_of_today_utc
from .state import Orchestrator

log = logging.getLogger("tanayos.chat")

HELP = """**Commands**
- `/projects` — projects with git + activity
- `/agents` — agents (active first)
- `/status` — overview: agents, open tasks, Claude usage
- `/start <project> <prompt>` — launch a Claude Code agent on a project
- `/stop <agent-id>` — stop an agent
- `/usage` — Claude Code usage windows + model usage today
- `/models` — available models and today's counts"""

SLASH = re.compile(r"^\s*/(\w+)\b\s*(.*)$", re.S)


# ---------------------------------------------------------------- formatting

def _ago(dt: datetime | None) -> str:
    if dt is None:
        return "never"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    s = int((now() - dt).total_seconds())
    if s < 60:
        return f"{max(s, 0)}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def _git_str(p: Project) -> str:
    g = p.git
    if g is None or not g.is_repo:
        return "not a git repo"
    bits = [f"`{g.branch or '?'}`"]
    bits.append(f"{g.changed_files} changed" if g.changed_files else "clean")
    if g.ahead or g.behind:
        bits.append(f"↑{g.ahead} ↓{g.behind}")
    return ", ".join(bits)


def fmt_projects(projects: list[Project]) -> str:
    if not projects:
        return "No projects configured. Add one in `projects/<id>.yaml`."
    lines = ["**Projects**", "", "| Project | Status | Git | Agents | Open tasks | Last activity |",
             "|---|---|---|---|---|---|"]
    for p in projects:
        lines.append(
            f"| **{p.name}** (`{p.id}`) | {p.status.value} | {_git_str(p)} | {p.active_agents} | "
            f"{p.active_tasks} | {_ago(p.last_activity)} |"
        )
    return "\n".join(lines)


def fmt_agents(agents: list[Agent], available: bool = True) -> str:
    if not agents:
        msg = "No agents yet."
        if not available:
            msg += " (Agent manager is not loaded, so agents can't be started right now.)"
        return msg
    lines = ["**Agents**", "", "| Agent | Project | Status | Task | Started |", "|---|---|---|---|---|"]
    for a in agents[:30]:
        task = (a.task or "").replace("\n", " ").replace("|", "\\|")
        if len(task) > 60:
            task = task[:57] + "..."
        lines.append(f"| `{a.id}` | {a.project_id or '—'} | {a.status.value} | {task or '—'} | {_ago(a.started_at)} |")
    return "\n".join(lines)


def fmt_tasks(tasks: list[Task]) -> str:
    if not tasks:
        return "No open tasks."
    lines = ["| Task | Project | Status | Agent |", "|---|---|---|---|"]
    for t in tasks[:20]:
        lines.append(f"| {t.title} (`{t.id}`) | {t.project_id or '—'} | {t.status.value} | {t.assigned_agent or '—'} |")
    return "\n".join(lines)


def fmt_number(n: int | float) -> str:
    n = float(n)
    for unit, div in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(n) >= div:
            return f"{n / div:.1f}{unit}"
    return f"{int(n)}"


async def fmt_usage(orch: Orchestrator) -> str:
    snap = await orch.claude_snapshot()
    lines = ["**Claude Code usage** _(self-calibrated estimates — Anthropic doesn't publish exact plan limits)_", ""]
    if snap.windows:
        lines += ["| Window | Weighted tokens | Limit | % | Level | Messages | Resets |", "|---|---|---|---|---|---|---|"]
        for w in snap.windows:
            resets = w.resets_at.strftime("%Y-%m-%d %H:%M UTC") if w.resets_at else "—"
            lines.append(
                f"| {w.window} | {fmt_number(w.weighted_tokens)} | {fmt_number(w.limit)} | {w.percent:.0f}% | "
                f"{w.level} | {w.messages} | {resets} |"
            )
    else:
        lines.append("No usage windows available.")
    if snap.active_sessions:
        lines.append(f"\nActive Claude sessions: {snap.active_sessions}")
    if snap.by_project:
        top = sorted(snap.by_project.items(), key=lambda kv: kv[1], reverse=True)[:5]
        lines.append("\n5h by project: " + ", ".join(f"{k}: {fmt_number(v)}" for k, v in top))
    if orch.components.get("usage_monitor") == "fallback":
        lines.append("\n_Usage monitor not loaded (`tanayos_agents` missing) — numbers are empty._")

    records = orch.db.usage_since(start_of_today_utc())
    lines += ["", "**Model usage today**"]
    if not records:
        lines.append("No model requests recorded today.")
    else:
        agg: dict[str, list[int]] = {}
        for r in records:
            k = f"{r.provider}:{r.model}"
            a = agg.setdefault(k, [0, 0, 0])
            a[0] += 1
            a[1] += r.input_tokens
            a[2] += r.output_tokens
        lines += ["| Model | Requests | In | Out |", "|---|---|---|---|"]
        for k, (n, i, o) in sorted(agg.items(), key=lambda kv: -kv[1][0]):
            lines.append(f"| {k} | {n} | {fmt_number(i)} | {fmt_number(o)} |")
    return "\n".join(lines)


async def fmt_models(orch: Orchestrator) -> str:
    from .app_helpers import merged_models  # local import to avoid cycle

    models = await merged_models(orch)
    if not models:
        return "No models reported." + (
            " (Model router not loaded.)" if orch.components.get("answerer") == "fallback" else ""
        )
    lines = ["**Models**", "", "| Model | Available | Loaded | Requests today | Tokens today | Quota |",
             "|---|---|---|---|---|---|"]
    for m in models:
        quota = f"{m.quota_used_today or 0}/{m.quota_limit}" if m.quota_limit else "—"
        lines.append(
            f"| {m.provider}:{m.name} | {'yes' if m.available else 'no'} | {'yes' if m.loaded else 'no'} | "
            f"{m.requests_today} | {fmt_number(m.tokens_today)} | {quota} |"
        )
    return "\n".join(lines)


async def fmt_status(orch: Orchestrator, project_id: str | None = None) -> str:
    if project_id:
        p = await orch.get_project(project_id)
        if p:
            agents = orch.list_agents(project_id=project_id)
            tasks = orch.db.list_tasks(project_id=project_id, status="TODO,IN_PROGRESS,BLOCKED,WAITING")
            active = [a for a in agents if a.status.value in ("QUEUED", "STARTING", "RUNNING", "WAITING")]
            out = [
                f"**{p.name}** — {p.status.value}",
                f"- Path: `{p.path}`",
                f"- Git: {_git_str(p)}" + (f" — last commit: _{p.git.last_commit}_" if p.git and p.git.last_commit else ""),
                f"- Active agents: {len(active)} · Open tasks: {len(tasks)} · Last activity: {_ago(p.last_activity)}",
            ]
            if active:
                out += ["", fmt_agents(active, orch.agents_available)]
            if tasks:
                out += ["", "**Open tasks**", "", fmt_tasks(tasks)]
            return "\n".join(out)

    projects = await orch.build_projects()
    active = orch.list_agents(active=True)
    tasks = orch.db.list_tasks(status="TODO,IN_PROGRESS,BLOCKED,WAITING")
    snap = await orch.claude_snapshot()
    usage = ", ".join(f"{w.window}: {w.percent:.0f}% ({w.level})" for w in snap.windows) or "n/a"
    out = [
        "**Status**",
        f"- Projects: {len(projects)} ({sum(1 for p in projects if p.status.value == 'ACTIVE')} active)",
        f"- Running agents: {len(active)}",
        f"- Open tasks: {len(tasks)}",
        f"- Claude usage: {usage}",
    ]
    if active:
        out += ["", fmt_agents(active, orch.agents_available)]
    if tasks:
        out += ["", "**Open tasks**", "", fmt_tasks(tasks)]
    return "\n".join(out)


def project_summary(orch: Orchestrator, decision: RouterDecision) -> str:
    """Short context string for the answerer."""
    cfgs = orch.project_configs()
    if decision.project:
        cfg = next((c for c in cfgs if c.id == decision.project), None)
        if cfg:
            row = orch.db.project_row(cfg.id)
            tasks = orch.db.list_tasks(project_id=cfg.id, status="TODO,IN_PROGRESS,BLOCKED,WAITING", limit=5)
            agents = orch.list_agents(project_id=cfg.id, active=True)
            git = orch.git._cache.get(cfg.path)
            g = git[1] if git else None
            lines = [
                f"Project: {cfg.name} (id {cfg.id}) — {row['description'] if row else cfg.description}",
                f"Path: {cfg.path}",
            ]
            if g and g.is_repo:
                lines.append(f"Git: branch {g.branch}, {g.changed_files} changed files, last commit: {g.last_commit}")
            if cfg.staging_url:
                lines.append(f"Staging: {cfg.staging_url}")
            lines.append(f"Active agents: {len(agents)}; open tasks: " + ("; ".join(t.title for t in tasks) or "none"))
            return "\n".join(lines)
    return "Projects: " + "; ".join(f"{c.name} ({c.id}): {c.description}" for c in cfgs)


# ---------------------------------------------------------------- handlers

class ChatService:
    def __init__(self, orch: Orchestrator) -> None:
        self.orch = orch

    def _reply(self, req: ChatRequest, content: str, **kw) -> ChatMessage:
        kw.setdefault("provider", "system")
        return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content, **kw)

    async def handle(self, req: ChatRequest) -> ChatMessage:
        user = ChatMessage(conversation_id=req.conversation_id, role="user", content=req.message)
        try:
            reply, decision = await self._dispatch(req)
        except Exception as exc:
            log.exception("chat failed")
            reply, decision = self._reply(req, f"Something went wrong handling that: `{exc!r}`"), None
        if decision is not None:
            user.route = decision
        self.orch.db.save_chat(user)
        self.orch.db.save_chat(reply)
        for m in (user, reply):
            await self.orch.bus.publish(
                Event(
                    type="chat.message", agent_id=m.agent_id,
                    project_id=(decision.project if decision else None),
                    data=m.model_dump(mode="json"),
                )
            )
        return reply

    async def _dispatch(self, req: ChatRequest) -> tuple[ChatMessage, RouterDecision | None]:
        m = SLASH.match(req.message)
        if m:
            return await self.slash(req, m.group(1).lower(), m.group(2).strip()), None

        orch = self.orch
        projects = orch.project_configs()
        has_image = bool(req.attachments)
        try:
            decision = await orch.router.route(req.message, projects, has_image=has_image)
        except Exception as exc:
            log.error("router failed (%r); using keyword fallback", exc)
            decision = await fallbacks.FallbackRouter().route(req.message, projects, has_image=has_image)
            decision.reason = f"router error, keyword fallback: {decision.reason}"
        if has_image and decision.intent != "image_question":
            decision.intent = "image_question"

        intent = decision.intent
        if intent == "system_query":
            return self._reply(req, await fmt_status(orch, decision.project), route=decision), decision
        if intent == "usage_query":
            return self._reply(req, await fmt_usage(orch), route=decision), decision
        if intent == "coding_task":
            return await self.coding_task(req, decision), decision
        if intent == "command":
            handled = await self.command(req, decision)
            if handled is not None:
                return handled, decision
        return await self.answer(req, decision), decision

    # ---- intents
    async def coding_task(self, req: ChatRequest, decision: RouterDecision) -> ChatMessage:
        orch = self.orch
        cfg = orch.project_config(decision.project) if decision.project else None
        if cfg is None:
            names = ", ".join(f"`{c.id}`" for c in orch.project_configs())
            return self._reply(
                req,
                "That sounds like a coding task, but I couldn't tell which project. "
                f"Say it again with a project name, or use `/start <project> <prompt>`. Projects: {names}",
                route=decision,
            )
        start_cmd = f"/start {cfg.id} {req.message.strip()}"
        if decision.risk.value == "high":
            # Deletes, prod pushes, credentials: never launch from free text. An explicit /start is the confirmation.
            return self._reply(
                req,
                f"This looks **high risk** ({decision.reason or 'delete / production / credentials'}), so I didn't "
                f"start an agent. If you're sure, run:\n\n`{start_cmd}`",
                route=decision, suggested_command=start_cmd, suggested_label=f"Start anyway on {cfg.name}",
            )
        if decision.decided_by != "rules" or decision.confidence < 0.8:
            # Only clear-cut coding requests start on their own; guesses ("X looks weird") ask first.
            return self._reply(
                req,
                f"Sounds like a coding task for **{cfg.name}**: _{decision.task_title or req.message.strip()}_. "
                f"Start Claude on it?",
                route=decision, suggested_command=start_cmd, suggested_label=f"Start Claude on {cfg.name}",
            )
        return await self._launch(req, cfg, req.message, decision.task_title, decision.skills or cfg.skills, decision)

    async def _launch(
        self, req: ChatRequest, cfg: ProjectConfig, prompt: str, title: str | None, skills: list[str],
        decision: RouterDecision | None,
    ) -> ChatMessage:
        orch = self.orch
        if not title:
            title = prompt.strip().splitlines()[0] if prompt.strip() else "Task"
        title = title[:120]
        task = await orch.create_task(Task(project_id=cfg.id, title=title, description=prompt))
        if not cfg.ship.use_worktree:
            return await self._launch_in_place(req, cfg, prompt, task, skills, decision)
        try:
            agent = await orch.start_agent(cfg, prompt, task_id=task.id, skills=list(skills))
        except fallbacks.AgentManagerUnavailable as exc:
            return self._reply(
                req,
                f"Created task **{task.title}** (`{task.id}`) on **{cfg.name}**, but I couldn't start an agent: "
                f"{exc} It stays in TODO.",
                route=decision,
            )
        except Exception as exc:
            log.exception("agent start failed")
            await orch.update_task(task, {"status": "FAILED"})
            return self._reply(
                req, f"Created task `{task.id}` but starting the agent failed: `{exc!r}`", route=decision
            )
        where = f" on branch `{agent.git_branch}`" if agent.git_branch else ""
        return self._reply(
            req,
            f"Started Claude Code agent `{agent.id}` on **{cfg.name}**{where} for task **{task.title}** "
            f"(`{task.id}`). Follow it in the terminal panel.",
            route=decision, provider="claude_code", agent_id=agent.id,
        )

    async def _launch_in_place(
        self, req: ChatRequest, cfg: ProjectConfig, prompt: str, task: Task, skills: list[str],
        decision: RouterDecision | None,
    ) -> ChatMessage:
        """Ship-workflow projects (no worktree): one session per folder, queue, pre-flight, checks, no pushes."""
        branch = cfg.ship.branch or "the current branch"
        try:
            res = await self.orch.ship.submit(cfg, prompt, task_id=task.id, skills=list(skills))
        except Exception as exc:
            log.exception("ship submit failed")
            await self.orch.update_task(task, {"status": "FAILED"})
            return self._reply(req, f"Created task `{task.id}` but starting the agent failed: `{exc!r}`", route=decision)
        after = ("When it finishes I'll run the checks"
                 + (f" ({', '.join(f'`{c}`' for c in cfg.ship.checks)})" if cfg.ship.checks else "")
                 + (", start the local dev server and open it" if cfg.ship.open_local_after else "")
                 + ". Nothing gets pushed until you click Push.")
        if res.status == "started" and res.agent is not None:
            return self._reply(
                req,
                f"Started Claude Code agent `{res.agent.id}` on **{cfg.name}**, working in place on `{branch}`, "
                f"for task **{task.title}** (`{task.id}`). {after}",
                route=decision, provider="claude_code", agent_id=res.agent.id,
            )
        if res.status == "queued":
            return self._reply(
                req,
                f"**{cfg.name}** already has an agent working in its folder, so task **{task.title}** (`{task.id}`) "
                f"is queued at position {res.position}. It starts automatically when the folder frees up. {after}",
                route=decision,
            )
        return self._reply(
            req,
            f"Created task **{task.title}** (`{task.id}`) on **{cfg.name}**, but couldn't start an agent:\n\n"
            f"{res.error}",
            route=decision,
        )

    async def command(self, req: ChatRequest, decision: RouterDecision) -> ChatMessage | None:
        text = req.message.strip()
        m = re.search(r"\b(stop|kill|cancel|restart)\b.*?\b(agent-[0-9a-f]+)\b", text, re.I)
        if m:
            verb = m.group(1).lower()
            return await (self._restart(req, m.group(2)) if verb == "restart" else self._stop(req, m.group(2)))
        m = re.match(r"^\s*(start|run|launch)\b\s+(?:an?\s+)?(?:agent\s+)?(?:on|in|for)?\s*(\S+)\s+(?:to\s+)?(.+)$",
                     text, re.I | re.S)
        if m:
            cfg = self.orch.resolve_project(m.group(2))
            if cfg:
                return await self._launch(req, cfg, m.group(3), None, decision.skills or cfg.skills, decision)
        if re.search(r"\b(status|show|list)\b", text, re.I):
            return self._reply(req, await fmt_status(self.orch, decision.project), route=decision)
        return None  # fall through to the answerer

    async def answer(self, req: ChatRequest, decision: RouterDecision) -> ChatMessage:
        orch = self.orch
        try:
            res = await orch.answerer.answer(
                req.message, decision, context=project_summary(orch, decision), attachments=req.attachments or None,
            )
        except Exception as exc:
            log.exception("answerer failed")
            return self._reply(req, f"The answer model failed: `{exc!r}`", route=decision, provider="error")
        usage = getattr(res, "usage", None)
        if usage is not None:
            await orch.usage_sink(usage)  # idempotent by id, in case the answerer already reported it
        return self._reply(
            req, getattr(res, "text", str(res)), route=decision,
            provider=getattr(res, "provider", None) or "unknown", handoff_url=getattr(res, "handoff_url", None),
        )

    # ---- slash commands
    async def slash(self, req: ChatRequest, cmd: str, arg: str) -> ChatMessage:
        orch = self.orch
        if cmd == "projects":
            return self._reply(req, fmt_projects(await orch.build_projects()))
        if cmd == "agents":
            agents = orch.list_agents()
            agents.sort(key=lambda a: a.status.value not in ("QUEUED", "STARTING", "RUNNING", "WAITING"))
            return self._reply(req, fmt_agents(agents, orch.agents_available))
        if cmd == "status":
            p = orch.resolve_project(arg) if arg else None
            return self._reply(req, await fmt_status(orch, p.id if p else None))
        if cmd == "usage":
            return self._reply(req, await fmt_usage(orch))
        if cmd == "models":
            return self._reply(req, await fmt_models(orch))
        if cmd == "start":
            parts = arg.split(None, 1)
            if len(parts) < 2:
                return self._reply(req, "Usage: `/start <project> <prompt>`")
            cfg = orch.resolve_project(parts[0])
            if cfg is None:
                names = ", ".join(f"`{c.id}`" for c in orch.project_configs())
                return self._reply(req, f"Unknown project `{parts[0]}`. Projects: {names}")
            return await self._launch(req, cfg, parts[1], None, cfg.skills, None)
        if cmd == "stop":
            if not arg:
                return self._reply(req, "Usage: `/stop <agent-id>`")
            return await self._stop(req, arg.split()[0])
        if cmd == "help":
            return self._reply(req, HELP)
        return self._reply(req, f"Unknown command `/{cmd}`.\n\n{HELP}")

    async def _stop(self, req: ChatRequest, agent_id: str) -> ChatMessage:
        try:
            agent = await self.orch.agent_manager.stop(agent_id)
        except fallbacks.AgentManagerUnavailable as exc:
            return self._reply(req, str(exc))
        except KeyError:
            return self._reply(req, f"No agent `{agent_id}`.")
        except Exception as exc:
            return self._reply(req, f"Couldn't stop `{agent_id}`: `{exc!r}`")
        self.orch.record_agent(agent)
        return self._reply(req, f"Stopped agent `{agent.id}` ({agent.status.value}).", agent_id=agent.id)

    async def _restart(self, req: ChatRequest, agent_id: str) -> ChatMessage:
        try:
            agent = await self.orch.agent_manager.restart(agent_id)
        except fallbacks.AgentManagerUnavailable as exc:
            return self._reply(req, str(exc))
        except Exception as exc:
            return self._reply(req, f"Couldn't restart `{agent_id}`: `{exc!r}`")
        self.orch.record_agent(agent)
        return self._reply(req, f"Restarted agent `{agent.id}` ({agent.status.value}).", agent_id=agent.id)


__all__ = ["ChatService"]
