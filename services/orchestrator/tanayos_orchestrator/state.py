"""Orchestrator core: owns the DB, event bus, graph and the sibling components; applies events to state."""
from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from tanayos_core.interfaces import EventBus
from tanayos_core.models import (
    Agent,
    AgentStatus,
    Event,
    Project,
    ProjectConfig,
    Task,
    TaskStatus,
    UsageRecord,
    now,
)

from . import fallbacks
from .db import ACTIVE_AGENT_STATUSES, OPEN_TASK_STATUSES, Database
from .devserver import DevServerManager
from .gitstatus import GitStatusCache
from .graph import GraphStore
from .settings import Settings

log = logging.getLogger("tanayos.orchestrator")

TERMINAL_AGENT = {AgentStatus.COMPLETED, AgentStatus.FAILED, AgentStatus.STOPPED}


def _accepts(fn: Any, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


class Orchestrator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(settings.db_path)
        self.graph = GraphStore(self.db)
        self.bus = EventBus()
        self.git = GitStatusCache(settings.git_cache_ttl_s)
        self.components: dict[str, str] = {}
        self.router: Any = None
        self.answerer: Any = None
        self.agent_manager: Any = None
        self.usage_monitor: Any = None
        self._bg: list[asyncio.Task] = []
        self._unsubscribe = None
        self.project_load_errors: dict[str, str] = {}
        from .ship import ShipService  # local import: ship.py type-hints Orchestrator

        self.devservers = DevServerManager(settings.data_dir, publish=self.bus.publish)  # re-adopts running servers
        self.ship = ShipService(self, self.devservers)
        from .attention import AttentionService

        self.attention = AttentionService(self)
        from .notifications import ProjectNotifier

        self.notifier = ProjectNotifier(self)
        self._unsubscribe_ship = None

    # ------------------------------------------------------------------ lifecycle
    async def startup(self) -> None:
        self.load_projects()
        self.build_components()
        self.notifier.startup_check()
        self._unsubscribe = self.bus.subscribe(self.on_event)
        self._unsubscribe_ship = self.bus.subscribe(self.ship.on_event)
        if self.components.get("usage_monitor") != "fallback":
            self._bg.append(asyncio.create_task(self._run_usage_monitor()))
        if hasattr(self.router, "warm"):  # load qwen + prime its prompt cache before the first message
            self._bg.append(asyncio.create_task(self.router.warm(self.project_configs())))
        await self.bus.publish(Event(type="server.started", data={"components": self.components}))

    async def shutdown(self) -> None:
        stop = Event(type="server.stopped", data={})
        try:
            self.db.save_event(stop)
        except Exception:
            pass
        for t in self._bg:
            t.cancel()
        for t in self._bg:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        if self._unsubscribe:
            self._unsubscribe()
        if self._unsubscribe_ship:
            self._unsubscribe_ship()
        try:
            await self.ship.shutdown()
        except Exception as exc:
            log.error("ship shutdown failed: %r", exc)
        try:
            await self.devservers.shutdown()  # dev servers keep running (re-adopted on the next start)
        except Exception as exc:
            log.error("dev server shutdown failed: %r", exc)
        self.db.close()

    async def _run_usage_monitor(self) -> None:
        try:
            await self.usage_monitor.run(self.bus)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("usage monitor crashed: %r", exc)

    # ------------------------------------------------------------------ components
    def build_components(self) -> None:
        s = self.settings
        force = s.force_fallbacks

        def attempt(label: str, module: str, factory: str, *args):
            if force:
                return None, "fallback (forced)"
            try:
                mod = importlib.import_module(module)
                obj = getattr(mod, factory)(*args)
                return obj, module
            except ImportError as exc:
                return None, f"fallback (import failed: {exc})"
            except Exception as exc:  # built but crashed
                log.exception("%s.%s failed", module, factory)
                return None, f"fallback ({factory} error: {exc!r})"

        reasons: dict[str, str] = {}
        self.router, reasons["router"] = attempt("router", "tanayos_router", "build_router", s)
        self.answerer, reasons["answerer"] = attempt("answerer", "tanayos_router", "build_answerer", s, self.usage_sink)
        if s.claude_enabled:
            self.agent_manager, reasons["agent_manager"] = attempt(
                "agent_manager", "tanayos_agents", "build_agent_manager", self.bus, s.data_dir
            )
            self.usage_monitor, reasons["usage_monitor"] = attempt(
                "usage_monitor", "tanayos_agents", "build_claude_usage_monitor",
                {
                    "claude_limit_5h_tokens": s.claude_limit_5h_tokens,
                    "claude_limit_7d_tokens": s.claude_limit_7d_tokens,
                    "projects": self.project_configs(),
                    "alert_state_path": str(s.data_dir / "usage_alerts.json"),
                },
            )
        else:
            self.agent_manager = fallbacks.FallbackAgentManager(
                "Claude is disconnected and disabled for TanayOS (CLAUDE_ENABLED=false)."
            )
            self.usage_monitor = fallbacks.FallbackUsageMonitor(
                s.claude_limit_5h_tokens, s.claude_limit_7d_tokens
            )
            reasons["agent_manager"] = "disabled (CLAUDE_ENABLED=false)"
            reasons["usage_monitor"] = "disabled (CLAUDE_ENABLED=false)"
        if self.router is None:
            self.router = fallbacks.FallbackRouter()
        if self.answerer is None:
            self.answerer = fallbacks.FallbackAnswerer()
        if self.agent_manager is None:
            self.agent_manager = fallbacks.FallbackAgentManager()
        if self.usage_monitor is None:
            self.usage_monitor = fallbacks.FallbackUsageMonitor(s.claude_limit_5h_tokens, s.claude_limit_7d_tokens)

        self.components = {k: ("fallback" if v.startswith("fallback") else v) for k, v in reasons.items()}
        self.component_details = reasons
        for k, v in reasons.items():
            log.warning("component %-14s -> %s", k, v) if v.startswith("fallback") else log.info(
                "component %-14s -> %s", k, v
            )

    @property
    def agents_available(self) -> bool:
        return not isinstance(self.agent_manager, fallbacks.FallbackAgentManager)

    # ------------------------------------------------------------------ projects
    def load_projects(self) -> list[ProjectConfig]:
        loaded: list[ProjectConfig] = []
        self.project_load_errors = {}
        pdir = self.settings.projects_dir
        if not pdir.is_dir():
            log.warning("projects dir %s missing", pdir)
            return loaded
        for f in sorted(pdir.glob("*.yaml")) + sorted(pdir.glob("*.yml")):
            try:
                raw = yaml.safe_load(f.read_text()) or {}
                raw.setdefault("id", f.stem)
                cfg = ProjectConfig.model_validate(raw)
                self.db.upsert_project_config(cfg)
                loaded.append(cfg)
            except Exception as exc:
                self.project_load_errors[f.name] = repr(exc)
                log.error("could not load %s: %r", f, exc)
        log.info("loaded %d projects from %s", len(loaded), pdir)
        return loaded

    def project_configs(self) -> list[ProjectConfig]:
        return [ProjectConfig.model_validate_json(r["config"]) for r in self.db.project_rows()]

    def project_config(self, project_id: str) -> ProjectConfig | None:
        row = self.db.project_row(project_id)
        return ProjectConfig.model_validate_json(row["config"]) if row else None

    def resolve_project(self, word: str | None) -> ProjectConfig | None:
        if not word:
            return None
        w = word.lower().strip()
        configs = self.project_configs()
        for c in configs:
            if w == c.id.lower() or w == c.name.lower() or w in (a.lower() for a in c.aliases):
                return c
        return None

    def agent_project_config(self, cfg: ProjectConfig) -> ProjectConfig:
        """Config handed to the agent manager: path with ~ expanded."""
        return cfg.model_copy(update={"path": str(Path(cfg.path).expanduser())})

    def write_project_yaml(self, cfg: ProjectConfig) -> Path:
        path = self.settings.projects_dir / f"{cfg.id}.yaml"
        data = cfg.model_dump(mode="json", exclude_none=True)
        # keep the file tidy: drop empty defaults
        for k in ("aliases", "skills", "description"):
            if not data.get(k):
                data.pop(k, None)
        self.settings.projects_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
        return path

    def _live_agents(self) -> list[Agent]:
        try:
            return list(self.agent_manager.list())
        except Exception:
            return []

    async def build_projects(self, only: str | None = None) -> list[Project]:
        rows = [self.db.project_row(only)] if only else self.db.project_rows()
        rows = [r for r in rows if r is not None]
        open_tasks = self.db.count_open_tasks()
        agents = self.list_agents(active=True)
        active_by_project: dict[str, int] = {}
        for a in agents:
            if a.project_id:
                active_by_project[a.project_id] = active_by_project.get(a.project_id, 0) + 1
        gits = await self.git.get_many([r["path"] for r in rows])
        cfgs = [ProjectConfig.model_validate_json(r["config"]) for r in rows]
        try:
            attention = self.attention.compute_all(cfgs)
        except Exception as exc:
            log.error("attention failed: %r", exc)
            attention = {}
        out = []
        for r, cfg in zip(rows, cfgs):
            out.append(
                Project(
                    id=cfg.id, name=cfg.name, path=cfg.path, status=r["status"], description=r["description"],
                    aliases=cfg.aliases, skills=cfg.skills, color=cfg.color, staging_url=cfg.staging_url,
                    last_activity=r["last_activity"], active_agents=active_by_project.get(cfg.id, 0),
                    active_tasks=open_tasks.get(cfg.id, 0), git=gits.get(r["path"]),
                    attention=attention.get(cfg.id, []),
                )
            )
        return out

    async def get_project(self, project_id: str) -> Project | None:
        res = await self.build_projects(only=project_id)
        return res[0] if res else None

    # ------------------------------------------------------------------ agents
    def list_agents(self, project_id: str | None = None, active: bool = False) -> list[Agent]:
        """DB snapshots merged with the live agent manager (live wins); live ones are re-snapshotted."""
        by_id: dict[str, Agent] = {a.id: a for a in self.db.list_agents()}
        for a in self._live_agents():
            prev = by_id.get(a.id)
            if prev is None or prev.model_dump() != a.model_dump():
                self.db.save_agent(a)
            by_id[a.id] = a
        agents = list(by_id.values())
        if project_id:
            agents = [a for a in agents if a.project_id == project_id]
        if active:
            agents = [a for a in agents if a.status.value in ACTIVE_AGENT_STATUSES]
        agents.sort(key=lambda a: (a.started_at or datetime.min.replace(tzinfo=now().tzinfo)), reverse=True)
        return agents

    def get_agent(self, agent_id: str) -> Agent | None:
        live = None
        try:
            live = self.agent_manager.get(agent_id)
        except Exception:
            pass
        if live is not None:
            self.db.save_agent(live)
            return live
        return self.db.get_agent(agent_id)

    def record_agent(self, agent: Agent) -> None:
        """Snapshot an agent and write its graph edges + task linkage."""
        self.db.save_agent(agent)
        if agent.task_id:
            self.graph.add_relation("Task", agent.task_id, "ASSIGNED_TO", "Agent", agent.id)
            task = self.db.get_task(agent.task_id)
            if task and task.assigned_agent != agent.id:
                task.assigned_agent = agent.id
                self.db.save_task(task)
        if agent.project_id:
            self.graph.add_relation("Agent", agent.id, "WORKS_IN", "Project", agent.project_id)
            self.db.touch_project(agent.project_id)

    def skill_context(self, skills: list[str]) -> str:
        parts: list[str] = []
        base = self.settings.skills_dir
        for skill in dict.fromkeys(skills):  # dedupe, keep order
            d = base / skill
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.md")):
                try:
                    parts.append(f"<!-- skill: {skill}/{f.name} -->\n{f.read_text().strip()}\n")
                except OSError:
                    continue
        return "\n".join(parts)

    async def start_agent(
        self, cfg: ProjectConfig, prompt: str, *, task_id: str | None = None, skills: list[str] | None = None,
        use_worktree: bool = True, workspace_note: str = "",
    ) -> Agent:
        if not self.settings.claude_enabled:
            raise fallbacks.AgentManagerUnavailable(
                "Claude is disconnected and disabled for TanayOS (CLAUDE_ENABLED=false)."
            )
        ctx = self.skill_context(list(skills if skills is not None else cfg.skills))
        from . import integrations  # memory, class directions, … for Claude runs too
        plug = integrations.context_for(self, project=cfg.id, topic=cfg.id, message=prompt)
        if plug:
            ctx = (ctx + "\n\n" if ctx else "") + plug
        extra: dict[str, Any] = {}
        if workspace_note:
            if _accepts(self.agent_manager.start, "workspace_note"):
                extra["workspace_note"] = workspace_note
            else:  # a manager without the kwarg: still deliver the instructions
                ctx = (ctx + "\n\n" if ctx else "") + workspace_note
        agent = await self.agent_manager.start(
            project=self.agent_project_config(cfg), prompt=prompt, task_id=task_id, skill_context=ctx,
            use_worktree=use_worktree, **extra,
        )
        if agent.project_id is None:
            agent.project_id = cfg.id
        if agent.task_id is None and task_id:
            agent.task_id = task_id
        self.record_agent(agent)
        if task_id:
            task = self.db.get_task(task_id)
            if task and task.status == TaskStatus.TODO:
                task.status = TaskStatus.IN_PROGRESS
                task.assigned_agent = agent.id
                self.db.save_task(task)
                await self.bus.publish(
                    Event(type="task.started", project_id=task.project_id, task_id=task.id, agent_id=agent.id,
                          data=task.model_dump(mode="json"))
                )
        return agent

    # ------------------------------------------------------------------ tasks
    async def create_task(self, task: Task) -> Task:
        self.db.save_task(task)
        if task.project_id:
            self.graph.add_relation("Project", task.project_id, "HAS_TASK", "Task", task.id)
            self.db.touch_project(task.project_id)
        if task.assigned_agent:
            self.graph.add_relation("Task", task.id, "ASSIGNED_TO", "Agent", task.assigned_agent)
        await self.bus.publish(
            Event(type="task.created", project_id=task.project_id, task_id=task.id, data=task.model_dump(mode="json"))
        )
        return task

    async def update_task(self, task: Task, changes: dict[str, Any]) -> Task:
        old_status = task.status
        merged = task.model_dump()
        merged.update(changes)
        merged["id"] = task.id
        new = Task.model_validate(merged)
        if new.status in (TaskStatus.DONE, TaskStatus.FAILED) and new.completed_at is None:
            new.completed_at = now()
        if new.status not in (TaskStatus.DONE, TaskStatus.FAILED) and "completed_at" not in changes:
            new.completed_at = None
        self.db.save_task(new)
        if new.project_id:
            self.graph.add_relation("Project", new.project_id, "HAS_TASK", "Task", new.id)
            self.db.touch_project(new.project_id)
        if new.assigned_agent:
            self.graph.add_relation("Task", new.id, "ASSIGNED_TO", "Agent", new.assigned_agent)
        etype = "task.updated"
        if new.status != old_status:
            etype = {TaskStatus.DONE: "task.completed", TaskStatus.FAILED: "task.failed",
                     TaskStatus.IN_PROGRESS: "task.started"}.get(new.status, "task.updated")
        await self.bus.publish(
            Event(type=etype, project_id=new.project_id, task_id=new.id, agent_id=new.assigned_agent,
                  data=new.model_dump(mode="json"))
        )
        return new

    # ------------------------------------------------------------------ usage
    async def usage_sink(self, record: UsageRecord) -> None:
        try:
            self.db.save_usage(record)
        except Exception as exc:
            log.error("usage_sink failed: %r", exc)

    # ------------------------------------------------------------------ events
    async def on_event(self, e: Event) -> None:
        if e.type in ("agent.progress", "devserver.status"):
            return  # high-volume + derived: the live Agent.progress (and agent state.json) hold the latest
        if e.type == "project.updated" and e.data.get("reason") == "attention":
            return  # derived live push, not activity
        self.db.save_event(e)
        if e.project_id and e.type not in ("usage.claude",):
            self.db.touch_project(e.project_id, e.ts)
        if e.type.startswith("agent.") and e.agent_id:
            await self._apply_agent_event(e)

    def _agent_from_event(self, e: Event) -> Agent | None:
        payload = e.data.get("agent") if isinstance(e.data.get("agent"), dict) else None
        if payload is None and "working_directory" in e.data and e.data.get("id") == e.agent_id:
            payload = e.data  # a full Agent dump; partial payloads (real agent.started) would mint a new id
        if payload is not None:
            try:
                return Agent.model_validate(payload)
            except Exception:
                pass
        try:
            live = self.agent_manager.get(e.agent_id)
        except Exception:
            live = None
        return live or self.db.get_agent(e.agent_id)

    async def _apply_agent_event(self, e: Event) -> None:
        if e.type == "agent.output":
            return  # high-volume; persisted as an event only
        agent = self._agent_from_event(e)
        status: AgentStatus | None = None
        if e.type == "agent.completed":
            status = AgentStatus.COMPLETED
        elif e.type == "agent.failed":
            status = AgentStatus.FAILED
        elif e.type == "agent.started":
            status = agent.status if agent and agent.status not in (AgentStatus.QUEUED,) else AgentStatus.RUNNING
        elif e.type == "agent.status" and e.data.get("status"):
            try:
                status = AgentStatus(str(e.data["status"]).upper())
            except ValueError:
                status = None

        if agent is not None:
            upd: dict[str, Any] = {}
            if status is not None:
                upd["status"] = status
            if e.project_id and not agent.project_id:
                upd["project_id"] = e.project_id
            if e.task_id and not agent.task_id:
                upd["task_id"] = e.task_id
            if "exit_code" in e.data and e.data["exit_code"] is not None:
                upd["exit_code"] = e.data["exit_code"]
            if e.data.get("summary"):
                upd["summary"] = e.data["summary"]
            if status in TERMINAL_AGENT and agent.finished_at is None:
                upd["finished_at"] = e.ts
            if status == AgentStatus.RUNNING and agent.started_at is None:
                upd["started_at"] = e.ts
            agent = agent.model_copy(update=upd)
            self.record_agent(agent)

        task_id = e.task_id or (agent.task_id if agent else None)
        if task_id and status is not None:
            target = {
                AgentStatus.COMPLETED: TaskStatus.DONE,
                AgentStatus.FAILED: TaskStatus.FAILED,
                AgentStatus.RUNNING: TaskStatus.IN_PROGRESS,
                AgentStatus.STARTING: TaskStatus.IN_PROGRESS,
                AgentStatus.WAITING: TaskStatus.WAITING,
            }.get(status)
            if e.type == "agent.started":
                target = TaskStatus.IN_PROGRESS
            task = self.db.get_task(task_id)
            if task and target and task.status != target:
                changes: dict[str, Any] = {"status": target}
                if agent and not task.assigned_agent:
                    changes["assigned_agent"] = agent.id
                await self.update_task(task, changes)

    # ------------------------------------------------------------------ helpers for chat/health
    async def claude_snapshot(self):
        try:
            return await self.usage_monitor.snapshot()
        except Exception as exc:
            log.error("usage snapshot failed: %r", exc)
            return await fallbacks.FallbackUsageMonitor(
                self.settings.claude_limit_5h_tokens, self.settings.claude_limit_7d_tokens
            ).snapshot()

    async def models(self):
        try:
            return list(await self.answerer.models())
        except Exception as exc:
            log.error("answerer.models failed: %r", exc)
            return []


__all__ = ["Orchestrator", "OPEN_TASK_STATUSES", "ACTIVE_AGENT_STATUSES"]
