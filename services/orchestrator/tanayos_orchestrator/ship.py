"""Ship workflow (docs/CONTRACTS.md "Ship workflow"). Deterministic, no LLM.

For projects with `ship.use_worktree: false` (Pantheon): one Claude session per folder, extra requests
queue; pre-flight (branch check + `git pull --ff-only`), agent runs in place, then checks, then the
local dev server is brought up and opened. Pushes happen ONLY through push()/promote(), which require
explicit confirm flags from the user's click. Nothing here ever force-pushes or checks out a branch.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import signal
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tanayos_core.models import (
    Agent,
    AgentStatus,
    ChatMessage,
    Event,
    ProjectConfig,
    ShipState,
    ShipStep,
    Task,
    TaskStatus,
    now,
)

from . import claude_procs
from . import report as rpt
from .db import canonical_chat_id
from .devserver import DevServerManager, port_listening

if TYPE_CHECKING:
    from .state import Orchestrator

log = logging.getLogger("tanayos.ship")

BUSY_STAGES = {"agent_running", "checking", "starting_server", "pushing", "promoting"}
ACTIVE_AGENT = {AgentStatus.QUEUED, AgentStatus.STARTING, AgentStatus.RUNNING, AgentStatus.WAITING}
TERMINAL_AGENT = {AgentStatus.COMPLETED, AgentStatus.FAILED, AgentStatus.STOPPED}
TAIL_LINES = 40


class ShipError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class QueueItem:
    prompt: str
    task_id: str | None = None
    skills: list[str] | None = None
    keep_report: bool = False  # send-back run: keep the reviewed report (and links) until the new report arrives


@dataclass
class SubmitResult:
    status: str  # "started" | "queued" | "failed"
    state: ShipState
    agent: Agent | None = None
    position: int | None = None  # 1-based queue position when queued
    error: str | None = None
    unavailable: bool = False  # agent manager not loaded (HTTP 503, task stays TODO)


@dataclass
class _Proj:
    state: ShipState
    queue: list[QueueItem] = field(default_factory=list)
    lock: asyncio.Lock | None = None
    head_before: str | None = None  # HEAD when the current agent started (for report.commits)


def ship_enabled(cfg: ProjectConfig) -> bool:
    return (not cfg.ship.use_worktree) or bool(cfg.ship.push_command)


def unsafe_push_reason(cmd: str) -> str | None:
    """Only plain `git push <remote> <refspec>` style commands; no force, delete, mirror or +refspecs."""
    try:
        toks = shlex.split(cmd)
    except ValueError as exc:
        return f"cannot parse command: {exc}"
    if toks[:2] != ["git", "push"]:
        return "only `git push ...` commands are allowed here"
    for t in toks[2:]:
        if t.startswith("--"):
            if t.startswith(("--force", "--mirror", "--delete", "--prune", "--all", "--no-verify")):
                return f"refusing unsafe flag {t!r}"
        elif t.startswith("-"):
            if any(c in t[1:] for c in "fd"):
                return f"refusing unsafe flag {t!r}"
        elif t.startswith("+") or t.startswith(":") or ":+" in t:
            return f"refusing forced/deleting refspec {t!r}"
    return None


def _tail(lines: deque | list[str], n: int = TAIL_LINES) -> str:
    return "\n".join(list(lines)[-n:]).strip()


async def run_command(cmd: str | list[str], cwd: Path, timeout: float,
                      on_output: Callable[[str], None] | None = None) -> tuple[int | None, str]:
    """Run a command in its own process group; returns (exit code or None on timeout/launch error, last lines)."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"  # never hang on a credential prompt
    env.pop("CLAUDECODE", None)
    lines: deque[str] = deque(maxlen=400)
    try:
        if isinstance(cmd, str):
            proc = await asyncio.create_subprocess_shell(
                cmd, cwd=str(cwd), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, env=env, start_new_session=True)
        else:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=str(cwd), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, env=env, start_new_session=True)
    except OSError as exc:
        return None, f"could not start {cmd!r}: {exc}"

    partial = ""

    async def pump() -> None:
        nonlocal partial
        assert proc.stdout is not None
        while True:
            chunk = await proc.stdout.read(4096)
            if not chunk:
                break
            partial += chunk.decode("utf-8", errors="replace").replace("\r\n", "\n")
            *done, partial = partial.split("\n")
            for line in done:
                lines.append(line.rsplit("\r", 1)[-1])
            if done and on_output:
                on_output(_tail(lines))
        await proc.wait()

    try:
        await asyncio.wait_for(pump(), timeout=timeout)
    except asyncio.TimeoutError:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
                break
            except asyncio.TimeoutError:
                continue
        if partial:
            lines.append(partial)
        return None, _tail(lines) + f"\n[timed out after {int(timeout)}s]"
    if partial:
        lines.append(partial)
    return proc.returncode, _tail(lines)


class ShipService:
    def __init__(self, orch: "Orchestrator", devservers: DevServerManager, *, check_timeout_s: float = 600.0,
                 git_timeout_s: float = 120.0, fetch_timeout_s: float = 30.0,
                 server_timeout_s: float = 120.0) -> None:
        self.orch = orch
        self.devservers = devservers
        self.check_timeout_s = check_timeout_s
        self.git_timeout_s = git_timeout_s
        self.fetch_timeout_s = fetch_timeout_s
        self.server_timeout_s = server_timeout_s
        self.dir = Path(orch.settings.data_dir) / "ship"
        self._projects: dict[str, _Proj] = {}
        self._handled_agents: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._last_publish: dict[str, float] = {}
        self._results: dict[str, str] = {}  # agent id -> raw final result text (from agent.completed)
        self._load()

    # ------------------------------------------------------------------ persistence
    def _path(self, pid: str) -> Path:
        return self.dir / f"{pid}.json"

    def _load(self) -> None:
        if not self.dir.is_dir():
            return
        for f in sorted(self.dir.glob("*.json")):
            try:
                raw = json.loads(f.read_text())
                st = ShipState.model_validate(raw["state"])
                queue = [QueueItem(**q) for q in raw.get("queue", [])]
            except Exception as exc:
                log.error("could not load %s: %r", f, exc)
                continue
            if st.stage in BUSY_STAGES:
                for s in st.steps:
                    if s.status == "running":
                        s.status = "failed"
                        s.detail = (s.detail + "\n" if s.detail else "") + "Interrupted: TanayOS restarted."
                        s.finished_at = now()
                st.stage = "failed"
                st.can_push = st.can_promote = False
            st.queue = [q.prompt for q in queue]
            st.recompute_review()
            self._projects[st.project_id] = _Proj(state=st, queue=queue, head_before=raw.get("head_before"))

    def _save(self, pid: str) -> None:
        p = self._projects[pid]
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path(pid).with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"state": p.state.model_dump(mode="json"),
                                   "queue": [asdict(q) for q in p.queue], "head_before": p.head_before}, indent=1))
        os.replace(tmp, self._path(pid))

    # ------------------------------------------------------------------ state helpers
    def _proj(self, cfg_or_id: ProjectConfig | str) -> _Proj:
        pid = cfg_or_id if isinstance(cfg_or_id, str) else cfg_or_id.id
        p = self._projects.get(pid)
        if p is None:
            p = self._projects[pid] = _Proj(state=ShipState(project_id=pid))
        if p.lock is None:
            p.lock = asyncio.Lock()
        if not isinstance(cfg_or_id, str):
            p.state.branch = cfg_or_id.ship.branch
        return p

    def state(self, cfg_or_id: ProjectConfig | str) -> ShipState:
        return self._proj(cfg_or_id).state

    def states_for(self, cfgs: list[ProjectConfig]) -> dict[str, dict]:
        return {c.id: self.state(c).model_dump(mode="json") for c in cfgs if ship_enabled(c)}

    async def _changed(self, pid: str) -> None:
        p = self._projects[pid]
        st = p.state
        st.queue = [q.prompt for q in p.queue]
        st.recompute_review()
        if st.stage == "ready_to_push" and st.commits_ahead == 0:
            st.stage = "idle"  # nothing new to push (agent made no commits); the report stays visible
        st.can_push = st.stage == "ready_to_push" and st.commits_ahead > 0
        cfg = self._cfg(pid)
        st.can_promote = st.stage == "pushed" and bool(cfg and cfg.ship.promote_command)
        st.updated_at = now()
        try:
            self._save(pid)
        except OSError as exc:
            log.error("could not persist ship state for %s: %r", pid, exc)
        self._last_publish[pid] = time.monotonic()
        await self.orch.bus.publish(Event(type="ship.updated", project_id=pid, agent_id=st.agent_id,
                                          task_id=st.task_id, data=st.model_dump(mode="json")))
        attention = getattr(self.orch, "attention", None)
        if attention is not None:
            await attention.refresh(pid)

    def _throttled_publish(self, pid: str) -> None:
        if time.monotonic() - self._last_publish.get(pid, 0) >= 1.0:
            self._spawn(self._changed(pid))

    @staticmethod
    def _begin(st: ShipState, name: str, detail: str = "") -> ShipStep:
        step = ShipStep(name=name, status="running", detail=detail, started_at=now())
        st.steps.append(step)
        return step

    @staticmethod
    def _end(step: ShipStep, status: str, detail: str | None = None) -> None:
        step.status = status  # type: ignore[assignment]
        if detail is not None:
            step.detail = detail
        step.finished_at = now()

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        t.add_done_callback(_log_task_error)
        return t

    def _cfg(self, pid: str) -> ProjectConfig | None:
        return self.orch.project_config(pid)

    @staticmethod
    def _path_of(cfg: ProjectConfig) -> Path:
        return Path(cfg.path).expanduser().resolve()

    def _agent_active_in(self, cfg: ProjectConfig) -> Agent | None:
        path = self._path_of(cfg)
        for a in self.orch._live_agents():
            if a.status in ACTIVE_AGENT:
                try:
                    if Path(a.working_directory).resolve() == path:
                        return a
                except OSError:
                    continue
        return None

    def busy_reason(self, cfg: ProjectConfig) -> str | None:
        st = self.state(cfg)
        if st.stage in BUSY_STAGES:
            return f"{cfg.name} is busy ({st.stage.replace('_', ' ')})"
        a = self._agent_active_in(cfg)
        if a is not None:
            return f"agent {a.id} is still running in {cfg.name}"
        return None

    # ------------------------------------------------------------------ git helpers
    async def _git(self, cfg: ProjectConfig, *args: str, timeout: float | None = None) -> tuple[int | None, str]:
        return await run_command(["git", *args], self._path_of(cfg), timeout or self.git_timeout_s)

    async def current_branch(self, cfg: ProjectConfig) -> str | None:
        rc, out = await self._git(cfg, "rev-parse", "--abbrev-ref", "HEAD", timeout=15)
        return out.strip().splitlines()[-1] if rc == 0 and out.strip() else None

    async def _pull_failure_message(self, cfg: ProjectConfig, rc: int, out: str) -> str:
        """Plain-English reason the pre-run pull failed (the raw git output goes in the step detail)."""
        branch = await self.current_branch(cfg) or "the branch"
        if "fast-forward" in out or "diverg" in out.lower():
            _, ahead = await self._git(cfg, "rev-list", "--count", f"origin/{branch}..HEAD")
            _, behind = await self._git(cfg, "rev-list", "--count", f"HEAD..origin/{branch}")
            _, mine = await self._git(cfg, "log", "--format=%h %s", f"origin/{branch}..HEAD")
            mine_list = "; ".join(l for l in mine.splitlines()[:3] if l.strip())
            return (f"Nothing was started: your local `{branch}` in {cfg.name} has {ahead.strip()} commit(s) "
                    f"that aren't on GitHub ({mine_list}) and GitHub has {behind.strip()} newer commit(s), so it "
                    f"can't just pull. Push or merge your local commit(s), or drop them if you don't need them, "
                    f"then try again.")
        if "local changes" in out or "would be overwritten" in out:
            return (f"Nothing was started: uncommitted changes in {cfg.name} conflict with the newer code on "
                    f"GitHub. Commit or stash them, then try again.")
        if "Could not resolve host" in out or "unable to access" in out:
            return f"Nothing was started: couldn't reach GitHub to pull {cfg.name} (offline?). Try again."
        return f"Nothing was started: `git pull --ff-only` failed in {cfg.name} (exit {rc}). Details are in the pull step."

    def _external_claude(self, path: Path) -> list[claude_procs.ClaudeProc]:
        """Claude sessions the user opened in this folder (VS Code, terminal); TanayOS's own agents excluded."""
        ours: set[int] = set()
        if self.orch.agents_available:
            ours = {a.process_id for a in self.orch.agent_manager.list() if a.process_id}
        return claude_procs.external_sessions(path, ours, procs=self.claude_procs_override)

    claude_procs_override: list | None = None  # tests inject fake process lists

    async def is_repo(self, cfg: ProjectConfig) -> bool:
        if not self._path_of(cfg).is_dir():
            return False
        rc, _ = await self._git(cfg, "rev-parse", "--show-toplevel", timeout=15)
        return rc == 0

    async def _branch_error(self, cfg: ProjectConfig) -> str | None:
        st = self.state(cfg)
        path = self._path_of(cfg)
        if not path.is_dir():
            return f"project folder {path} does not exist"
        cur = await self.current_branch(cfg)
        st.current_branch = cur
        if cur is None:
            return f"{path} is not a git repository (or has no commits)"
        if cur == "HEAD":
            return f"{cfg.name} is on a detached HEAD; check out a branch yourself first"
        want = cfg.ship.branch
        if want and cur != want:
            return (f"{cfg.name} is on branch `{cur}`, but the ship workflow requires `{want}`. "
                    f"TanayOS never switches branches for you (that could clobber uncommitted work): "
                    f"run `git checkout {want}` in {path} yourself, then try again.")
        return None

    async def _commits_ahead(self, cfg: ProjectConfig, *, fetch: bool) -> tuple[int, str]:
        cur = await self.current_branch(cfg)
        if cur is None:
            return 0, "(not a git repository)"
        branch = cfg.ship.branch or cur
        if branch == "HEAD":
            return 0, "(detached HEAD)"
        note = ""
        if fetch:
            rc, out = await self._git(cfg, "fetch", "origin", branch, timeout=self.fetch_timeout_s)
            if rc != 0:
                note = f"(git fetch failed, using the last known origin/{branch}: {out.splitlines()[-1] if out else rc})"
        rc, out = await self._git(cfg, "rev-list", "--count", f"origin/{branch}..HEAD", timeout=15)
        try:
            return (int(out.strip().splitlines()[-1]) if rc == 0 else 0), note
        except (ValueError, IndexError):
            return 0, note or out

    async def _rev(self, cfg: ProjectConfig, ref: str) -> str | None:
        rc, out = await self._git(cfg, "rev-parse", "--verify", "--quiet", ref, timeout=15)
        return out.strip().splitlines()[-1] if rc == 0 and out.strip() else None

    # ------------------------------------------------------------------ read
    async def refresh(self, cfg: ProjectConfig) -> ShipState:
        """Cheap local refresh (no network): current branch + commits ahead of the last fetched origin ref."""
        p = self._proj(cfg)
        st = p.state
        self._heal_missed_finish(cfg)
        if st.stage not in BUSY_STAGES and self._path_of(cfg).is_dir():
            before = (st.current_branch, st.commits_ahead)
            st.current_branch = await self.current_branch(cfg)
            if st.current_branch:
                st.commits_ahead, _ = await self._commits_ahead(cfg, fetch=False)
            stale = st.stage == "ready_to_push" and st.commits_ahead == 0
            if before != (st.current_branch, st.commits_ahead) or stale:
                await self._changed(cfg.id)
        return st

    def _heal_missed_finish(self, cfg: ProjectConfig) -> None:
        st = self.state(cfg)
        if st.stage == "agent_running" and st.agent_id and st.agent_id not in self._handled_agents:
            a = self.orch.agent_manager.get(st.agent_id) if self.orch.agents_available else None
            if a is not None and a.status in TERMINAL_AGENT:
                outcome = {AgentStatus.COMPLETED: "completed", AgentStatus.FAILED: "failed"}.get(a.status, "stopped")
                self._spawn(self._agent_finished(cfg.id, a.id, outcome))

    # ------------------------------------------------------------------ submit / queue
    async def submit(self, cfg: ProjectConfig, prompt: str, *, task_id: str | None = None,
                     skills: list[str] | None = None, keep_report: bool = False) -> SubmitResult:
        p = self._proj(cfg)
        assert p.lock is not None
        async with p.lock:
            item = QueueItem(prompt=prompt, task_id=task_id, skills=list(skills) if skills is not None else None,
                             keep_report=keep_report)
            p.queue.append(item)
            if self.busy_reason(cfg):
                await self._changed(cfg.id)
                return SubmitResult("queued", p.state, position=p.queue.index(item) + 1)
            res = await self._start_next_locked(cfg)
        if item in p.queue:  # an older queued request went first
            return SubmitResult("queued", p.state, position=p.queue.index(item) + 1, agent=res.agent if res else None)
        return res or SubmitResult("failed", p.state, error="nothing to start")

    async def drain(self, cfg: ProjectConfig) -> SubmitResult | None:
        p = self._proj(cfg)
        assert p.lock is not None
        async with p.lock:
            if not p.queue or self.busy_reason(cfg):
                return None
            return await self._start_next_locked(cfg)

    async def _start_next_locked(self, cfg: ProjectConfig) -> SubmitResult:
        p = self._proj(cfg)
        st = p.state
        item = p.queue.pop(0)
        st.steps = []
        st.agent_id = None
        st.task_id = item.task_id
        st.stage = "agent_running"
        if not item.keep_report:  # a send-back run keeps the reviewed report until its own report replaces it
            st.report = None
            st.links = []
            st.sent_back = False
        st.local_url = None
        st.ready_notice = False
        st.questions = []
        st.preexisting_changes = []
        p.head_before = None
        err = await self._preflight(cfg)
        if err:
            st.stage = "failed"
            await self._changed(cfg.id)
            await self._fail_task(item.task_id)
            return SubmitResult("failed", st, error=err)
        if st.current_branch:
            p.head_before = await self._rev(cfg, "HEAD")
        step = self._begin(st, "agent", "starting Claude Code in place")
        await self._changed(cfg.id)
        try:
            agent = await self.orch.start_agent(cfg, item.prompt, task_id=item.task_id, skills=item.skills,
                                                use_worktree=False,
                                                workspace_note=rpt.workspace_note(st.preexisting_changes))
        except Exception as exc:
            msg = str(exc) or repr(exc)
            self._end(step, "failed", f"could not start the agent: {msg}")
            st.stage = "failed"
            await self._changed(cfg.id)
            unavailable = type(exc).__name__ == "AgentManagerUnavailable"
            if not unavailable:
                await self._fail_task(item.task_id)
            return SubmitResult("failed", st, error=msg, unavailable=unavailable)
        st.agent_id = agent.id
        if item.keep_report:
            st.sent_back = True  # the needs_work items are with Claude now (clears the needs_work attention)
        step.detail = f"agent {agent.id} running on `{agent.git_branch or cfg.ship.branch}`"
        await self._changed(cfg.id)
        if agent.status in TERMINAL_AGENT:  # finished before we recorded it (e.g. launch failure)
            outcome = {AgentStatus.COMPLETED: "completed", AgentStatus.FAILED: "failed"}.get(agent.status, "stopped")
            self._spawn(self._agent_finished(cfg.id, agent.id, outcome))
        return SubmitResult("started", st, agent=agent)

    async def _fail_task(self, task_id: str | None) -> None:
        if not task_id:
            return
        task = self.orch.db.get_task(task_id)
        if task and task.status not in (TaskStatus.DONE, TaskStatus.FAILED):
            await self.orch.update_task(task, {"status": TaskStatus.FAILED})

    async def _preflight(self, cfg: ProjectConfig) -> str | None:
        st = self.state(cfg)
        path = self._path_of(cfg)
        if not path.is_dir():
            msg = f"project folder {path} does not exist"
            st.steps.append(ShipStep(name="branch", status="failed", detail=msg, finished_at=now()))
            return msg
        busy = await asyncio.to_thread(self._external_claude, path)
        if busy:
            when = f" (open since {busy[0].started})" if busy[0].started else ""
            msg = (f"Can't do it right now: another Claude instance is already running in {cfg.name}{when}. "
                   f"Close that session (or wait for it to finish), then try again.")
            st.steps.append(ShipStep(name="workspace", status="failed", detail=msg, finished_at=now()))
            return msg
        if not await self.is_repo(cfg):
            st.current_branch = None
            if cfg.ship.branch:
                msg = f"{path} is not a git repository, but ship.branch requires `{cfg.ship.branch}`"
                st.steps.append(ShipStep(name="branch", status="failed", detail=msg, finished_at=now()))
                return msg
            st.steps.append(ShipStep(name="branch", status="skipped", detail="not a git repository"))
            st.steps.append(ShipStep(name="pull", status="skipped", detail="not a git repository"))
            return None
        step = self._begin(st, "branch", f"checking current branch (expecting `{cfg.ship.branch or 'any'}`)")
        await self._changed(cfg.id)
        err = await self._branch_error(cfg)
        if err:
            self._end(step, "failed", err)
            return err
        self._end(step, "ok", f"on `{st.current_branch}`")
        if cfg.ship.pull_before_start:
            step = self._begin(st, "pull", "git pull --ff-only")
            await self._changed(cfg.id)
            rc, out = await self._git(cfg, "pull", "--ff-only")
            if rc != 0:
                msg = await self._pull_failure_message(cfg, rc, out)
                self._end(step, "failed", f"{msg}\n\n{out}".strip())  # full git output stays in the step
                return msg
            self._end(step, "ok", out or "up to date")
        else:
            st.steps.append(ShipStep(name="pull", status="skipped", detail="pull_before_start is off"))
        await self._record_preexisting(cfg)
        return None

    async def _record_preexisting(self, cfg: ProjectConfig) -> None:
        """Files the user already had modified/untracked: told to the agent (don't revert) and shown in the UI.
        Informational only, never a failure."""
        st = self.state(cfg)
        rc, out = await self._git(cfg, "status", "--porcelain", "--untracked-files=all", timeout=30)
        if rc != 0:
            st.steps.append(ShipStep(name="workspace", status="skipped", detail=f"git status failed: {out}"[:500],
                                     finished_at=now()))
            return
        st.preexisting_changes = rpt.parse_porcelain(out)
        files = st.preexisting_changes
        if files:
            shown = "\n".join(files[:30]) + (f"\n(+{len(files) - 30} more)" if len(files) > 30 else "")
            detail = (f"{len(files)} file{'s' if len(files) != 1 else ''} already had uncommitted changes; "
                      f"left as they are and the agent was told not to revert them:\n{shown}")
        else:
            detail = "clean: no uncommitted changes before the agent started"
        st.steps.append(ShipStep(name="workspace", status="ok", detail=detail, started_at=now(), finished_at=now()))

    # ------------------------------------------------------------------ agent events
    async def on_event(self, e: Event) -> None:
        if e.type not in ("agent.completed", "agent.failed", "agent.status") or not e.agent_id:
            return
        if e.type == "agent.completed":
            outcome = "completed"
            if isinstance(e.data.get("result"), str):
                self._results[e.agent_id] = e.data["result"]
        elif e.type == "agent.failed":
            outcome = "failed"
        else:
            outcome = {"COMPLETED": "completed", "FAILED": "failed", "STOPPED": "stopped"}.get(
                str(e.data.get("status", "")).upper())
        if outcome is None:
            return
        for pid, p in list(self._projects.items()):
            if p.state.agent_id == e.agent_id and p.state.stage == "agent_running":
                await self._agent_finished(pid, e.agent_id, outcome)
                return
        # Some other agent freed a ship folder that has waiting requests.
        if e.project_id and e.project_id in self._projects and self._projects[e.project_id].queue:
            cfg = self._cfg(e.project_id)
            if cfg is not None and not cfg.ship.use_worktree:
                self._spawn(self.drain(cfg))

    async def _agent_finished(self, pid: str, agent_id: str, outcome: str) -> None:
        if agent_id in self._handled_agents:
            return
        cfg = self._cfg(pid)
        p = self._projects.get(pid)
        if cfg is None or p is None or p.state.agent_id != agent_id or p.state.stage != "agent_running":
            return
        self._handled_agents.add(agent_id)
        st = p.state
        a = self.orch.get_agent(agent_id)
        summary = (a.summary or "") if a else ""
        step = next((s for s in reversed(st.steps) if s.name == "agent"), None) or self._begin(st, "agent")
        if outcome == "completed":
            self._end(step, "ok", (summary or "agent completed")[-2000:])
            st.report = await self._build_report(cfg, agent_id, summary)
            st.sent_back = False
            st.questions = list(st.report.questions)
            await self._changed(pid)
            self._spawn(self._post_agent(cfg))
        else:
            self._end(step, "failed", (summary or f"agent {outcome}")[-2000:])
            st.stage = "failed"
            await self._changed(pid)
            await self.drain(cfg)

    # ------------------------------------------------------------------ report
    def _raw_result(self, agent_id: str) -> str | None:
        if agent_id in self._results:
            return self._results.pop(agent_id)
        raw = Path(self.orch.settings.data_dir) / "agents" / f"{agent_id}.raw.jsonl"
        try:
            lines = raw.read_text(errors="replace").splitlines()
        except OSError:
            return None
        for line in reversed(lines):
            if '"result"' not in line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "result" and isinstance(ev.get("result"), str):
                return ev["result"]
        return None

    async def _build_report(self, cfg: ProjectConfig, agent_id: str, summary: str):
        report = rpt.parse_ship_report(self._raw_result(agent_id) or summary)
        head = self._projects[cfg.id].head_before
        if head:
            rc, out = await self._git(cfg, "log", "--no-color", "--format=%h %s", f"{head}..HEAD", timeout=15)
            if rc == 0:
                report.commits = [x for x in out.splitlines() if x.strip()][:50]
        return report

    async def check_report_item(self, cfg: ProjectConfig, section: str, index: int, checked: bool) -> ShipState:
        p = self._proj(cfg)
        st = p.state
        if st.report is None:
            raise ShipError(409, f"{cfg.name} has no ship report yet")
        if section not in ("fixed", "not_fixed"):
            raise ShipError(400, "section must be 'fixed' or 'not_fixed'")
        items = st.report.fixed if section == "fixed" else st.report.not_fixed
        if not 0 <= index < len(items):
            raise ShipError(404, f"no {section} item #{index} (report has {len(items)})")
        items[index].set_verdict("fixed" if checked else "unchecked")
        await self._changed(cfg.id)
        return st

    async def set_verdict(self, cfg: ProjectConfig, section: str, index: int, verdict: str,
                          note: str | None = None) -> ShipState:
        """The user's verdict on one report item while verifying on the running site (side panel)."""
        p = self._proj(cfg)
        st = p.state
        if st.report is None:
            raise ShipError(409, f"{cfg.name} has no ship report yet")
        if section not in ("fixed", "not_fixed"):
            raise ShipError(400, "section must be 'fixed' or 'not_fixed'")
        if verdict not in ("unchecked", "fixed", "needs_work"):
            raise ShipError(400, "verdict must be 'unchecked', 'fixed' or 'needs_work'")
        items = st.report.fixed if section == "fixed" else st.report.not_fixed
        if not 0 <= index < len(items):
            raise ShipError(404, f"no {section} item #{index} (report has {len(items)})")
        items[index].set_verdict(verdict, None if note is None else note.strip()[:4000])  # type: ignore[arg-type]
        if verdict == "needs_work":
            st.sent_back = False  # something new needs work: glow again until it is sent back
        await self._changed(cfg.id)
        return st

    async def send_back(self, cfg: ProjectConfig, note: str | None = None) -> dict[str, Any]:
        """Start (or queue) a follow-up Claude run in place for every needs_work item. Same path as any in-place
        run: queue when busy, branch/pull pre-flight, checks, no pushes. The reviewed report stays until the new
        run's report replaces it."""
        p = self._proj(cfg)
        st = p.state
        items = [i for i in (st.report.fixed + st.report.not_fixed if st.report else []) if i.verdict == "needs_work"]
        if not items:
            raise ShipError(409, f"{cfg.name} has no items marked needs work")
        if any(q.keep_report for q in p.queue):
            raise ShipError(409, f"{cfg.name} already has a send-back waiting in the queue")
        note = (note or "").strip()[:4000] or None
        prompt = rpt.send_back_prompt(cfg, items, note)
        conv = None
        try:
            conv = self.orch.db.origin_conversation(st.agent_id, st.task_id, topic=cfg.id)
        except Exception:
            pass
        n = len(items)
        task = Task(project_id=cfg.id, title=f"Fix {n} item{'s' if n != 1 else ''} sent back from review",
                    description=prompt)
        try:
            task = await self.orch.create_task(task)
            if conv:
                self.orch.db.set_origin(task.id, conv)
        except Exception as exc:
            log.error("could not create the send-back task: %r", exc)
            task = None
        res = await self.submit(cfg, prompt, task_id=task.id if task else None, keep_report=True)
        if res.status == "failed":
            raise ShipError(503 if res.unavailable else 409, res.error or "could not start the follow-up run")
        if res.status == "started" and res.agent is not None and conv:
            self.orch.db.set_origin(res.agent.id, conv)
        titles = "; ".join(rpt.one_line(i.title, 80) for i in items[:6]) + (f" (+{n - 6} more)" if n > 6 else "")
        where = "" if res.status == "started" else f" (queued at position {res.position}; it starts when the folder frees up)"
        await self._chat(cfg.id, f"Sent {n} item{'s' if n != 1 else ''} back to Claude on **{cfg.name}**{where}: "
                                 f"{titles}" + (f"\n\nYour note: {rpt.one_line(note, 300)}" if note else ""),
                         conversation_id=conv)
        out: dict[str, Any] = {"status": res.status, "items": n}
        if res.agent is not None and res.status == "started":
            out["agent_id"] = res.agent.id
        if res.position is not None:
            out["position"] = res.position
        return out

    async def _chat(self, pid: str, content: str, conversation_id: str | None = None) -> None:
        """Assistant chat message (persisted like chat replies, published as chat.message)."""
        st = self._projects[pid].state
        conv = conversation_id
        if not conv:
            try:  # the conversation that started this run; else the project's (canonical) topic chat
                conv = self.orch.db.origin_conversation(st.agent_id, st.task_id, topic=pid) or canonical_chat_id(pid)
            except Exception:
                conv = canonical_chat_id(pid)
        m = ChatMessage(conversation_id=conv, role="assistant", content=content, provider="system")
        try:
            self.orch.db.save_chat(m)
        except Exception as exc:
            log.error("could not save ship chat message: %r", exc)
        await self.orch.bus.publish(Event(type="chat.message", project_id=pid, agent_id=st.agent_id,
                                          task_id=st.task_id, data=m.model_dump(mode="json")))

    # ------------------------------------------------------------------ checks + dev server
    async def rerun_checks(self, cfg: ProjectConfig) -> ShipState:
        p = self._proj(cfg)
        assert p.lock is not None
        async with p.lock:
            reason = self.busy_reason(cfg)
            if reason:
                raise ShipError(409, f"can't run checks now: {reason}")
            p.state.steps = [s for s in p.state.steps if s.name in ("branch", "pull", "workspace", "agent")]
            p.state.stage = "checking"
            await self._changed(cfg.id)
        self._spawn(self._post_agent(cfg))
        return p.state

    async def _post_agent(self, cfg: ProjectConfig) -> None:
        pid = cfg.id
        st = self.state(cfg)
        path = self._path_of(cfg)
        st.stage = "checking"
        await self._changed(pid)
        failed = False
        for cmd in cfg.ship.checks:
            if failed:
                st.steps.append(ShipStep(name=cmd, status="skipped", detail="an earlier check failed"))
                continue
            step = self._begin(st, cmd, f"$ {cmd}")
            await self._changed(pid)

            def on_output(tail: str, step: ShipStep = step) -> None:
                step.detail = tail
                self._throttled_publish(pid)

            rc, out = await run_command(cmd, path, self.check_timeout_s, on_output)
            if rc == 0:
                self._end(step, "ok", out or "ok")
            else:
                failed = True
                why = "timed out" if rc is None else f"exit {rc}"
                self._end(step, "failed", f"{out}\n[{cmd} failed: {why}]".strip())
            await self._changed(pid)
        if failed:
            st.commits_ahead, _ = await self._commits_ahead(cfg, fetch=True)
            st.stage = "checks_failed"
            await self._changed(pid)
            if st.report is not None:
                bad = [s.name for s in st.steps if s.status == "failed" and s.name in cfg.ship.checks]
                await self._chat(pid, rpt.ready_message(cfg, st, failed_checks=bad))
            await self.drain(cfg)
            return

        if cfg.ship.open_local_after and cfg.development and cfg.development.port:
            st.stage = "starting_server"
            step = self._begin(st, "dev server", f"ensuring {self.devservers.url_of(cfg)} is up")
            await self._changed(pid)
            try:
                port = self.devservers.port_of(cfg)
                was_running = self.devservers._alive(cfg.id) is not None or (
                    bool(port) and await asyncio.to_thread(port_listening, port))
                # same path as the UI's /launch: start if down (publishes server.started), wait until it serves
                info = await self.devservers.wait_probe(cfg, None, self.server_timeout_s)
                if info["state"] == "ready":
                    url = self.devservers.url_of(cfg)
                    st.local_url = url
                    # No browser auto-open: the UI shows a "Task done — Open localhost" notice (ready_notice).
                    who = "started by TanayOS" if info.get("managed") and not was_running else "already running"
                    self._end(step, "ok", f"{info.get('detail') or 'ready'} ({who}); ready at {url}")
                else:
                    tail = info.get("log_tail") or ""
                    self._end(step, "failed", (info.get("detail") or "dev server not ready") + (f"\n{tail}" if tail else ""))
            except Exception as exc:
                self._end(step, "failed", f"could not start the dev server: {exc}")
            await self._changed(pid)

        ahead, note = await self._commits_ahead(cfg, fetch=True)
        st.commits_ahead = ahead
        st.current_branch = await self.current_branch(cfg)
        st.stage = "ready_to_push"
        if st.current_branch is None:
            st.steps.append(ShipStep(name="commits", status="skipped", detail="not a git repository; nothing to push"))
        elif ahead == 0:
            st.steps.append(ShipStep(name="commits", status="ok", started_at=now(), finished_at=now(),
                                     detail=f"nothing to push: `{st.current_branch}` matches origin {note}".strip()))
        st.links = rpt.build_links(cfg, st.local_url)
        st.ready_notice = bool(st.local_url)
        await self._changed(pid)
        if st.report is not None:
            await self._chat(pid, rpt.ready_message(cfg, st))
        await self.drain(cfg)

    async def clear_questions(self, cfg: ProjectConfig | str) -> ShipState:
        """The user answered (a chat message routed to this project) or dismissed Claude's open questions."""
        st = self.state(cfg)
        if st.questions:
            st.questions = []
            await self._changed(st.project_id)
        return st

    async def ack(self, cfg: ProjectConfig) -> ShipState:
        """The user saw/dismissed the "Task done — Open localhost" notice."""
        st = self.state(cfg)
        if st.ready_notice:
            st.ready_notice = False
            await self._changed(cfg.id)
        return st

    # ------------------------------------------------------------------ push / promote (user click only)
    async def push(self, cfg: ProjectConfig, *, confirm: bool) -> ShipState:
        if confirm is not True:
            raise ShipError(400, "push requires {\"confirm\": true} from the user's click")
        cmd = cfg.ship.push_command
        if not cmd:
            raise ShipError(409, f"{cfg.name} has no ship.push_command configured")
        bad = unsafe_push_reason(cmd)
        if bad:
            raise ShipError(409, f"push_command rejected: {bad}")
        p = self._proj(cfg)
        assert p.lock is not None
        async with p.lock:
            st = p.state
            reason = self.busy_reason(cfg)
            if reason:
                raise ShipError(409, f"can't push now: {reason}")
            if st.stage != "ready_to_push":
                raise ShipError(409, f"can't push from stage `{st.stage}`: checks must pass first (stage ready_to_push)")
            err = await self._branch_error(cfg)
            if err:
                raise ShipError(409, err)
            ahead, note = await self._commits_ahead(cfg, fetch=True)
            st.commits_ahead = ahead
            if ahead <= 0:
                await self._changed(cfg.id)
                raise ShipError(409, f"nothing to push: `{st.current_branch}` has no commits ahead of origin {note}".strip())
            st.stage = "pushing"
            step = self._begin(st, "push", f"$ {cmd}")
            await self._changed(cfg.id)
        rc, out = await run_command(shlex.split(cmd), self._path_of(cfg), self.git_timeout_s)
        pushed = rc == 0
        if pushed:
            self._end(step, "ok", out or "pushed")
            st.stage = "pushed"
            st.links = rpt.build_links(cfg, st.local_url)
        else:
            self._end(step, "failed", f"{out}\n[push failed: {'timed out' if rc is None else f'exit {rc}'}]".strip())
            st.stage = "ready_to_push"
        st.commits_ahead, _ = await self._commits_ahead(cfg, fetch=False)
        await self._changed(cfg.id)
        if pushed:
            await self._chat(cfg.id, rpt.pushed_message(cfg, st, cfg.ship.branch or st.current_branch))
        if p.queue:
            self._spawn(self.drain(cfg))
        return st

    async def promote(self, cfg: ProjectConfig, *, confirm: bool, verified_staging: bool) -> ShipState:
        if confirm is not True or verified_staging is not True:
            raise ShipError(400, "promote requires {\"confirm\": true, \"verified_staging\": true} from the user's click")
        cmd = cfg.ship.promote_command
        if not cmd:
            raise ShipError(409, f"{cfg.name} has no ship.promote_command configured")
        bad = unsafe_push_reason(cmd)
        if bad:
            raise ShipError(409, f"promote_command rejected: {bad}")
        branch = cfg.ship.branch
        p = self._proj(cfg)
        assert p.lock is not None
        async with p.lock:
            st = p.state
            reason = self.busy_reason(cfg)
            if reason:
                raise ShipError(409, f"can't promote now: {reason}")
            err = await self._branch_error(cfg)
            if err:
                raise ShipError(409, err)
            if st.stage != "pushed":
                if not branch:
                    raise ShipError(409, "promote needs ship.branch configured")
                rc, out = await self._git(cfg, "fetch", "origin", branch, timeout=self.fetch_timeout_s)
                if rc != 0:
                    raise ShipError(409, f"can't verify that `{branch}` was pushed (git fetch failed): {out}")
                head, remote = await self._rev(cfg, "HEAD"), await self._rev(cfg, f"origin/{branch}")
                if not head or head != remote:
                    raise ShipError(409, f"push `{branch}` first: local {branch} ({(head or '?')[:8]}) "
                                         f"!= origin/{branch} ({(remote or 'missing')[:8]}). "
                                         f"Promote only runs after staging was pushed and verified.")
            st.stage = "promoting"
            step = self._begin(st, "promote", f"$ {cmd}")
            await self._changed(cfg.id)
        rc, out = await run_command(shlex.split(cmd), self._path_of(cfg), self.git_timeout_s)
        if rc != 0:
            self._end(step, "failed", f"{out}\n[promote failed: {'timed out' if rc is None else f'exit {rc}'}; "
                                      f"nothing was forced]".strip())
            st.stage = "pushed"
            await self._changed(cfg.id)
            return st
        report = out or "promoted"
        target = shlex.split(cmd)[-1].split(":")[-1] if ":" in shlex.split(cmd)[-1] else None
        await self._git(cfg, "fetch", "origin", timeout=self.fetch_timeout_s)
        if target and branch:
            t_sha, b_sha = await self._rev(cfg, f"origin/{target}"), await self._rev(cfg, f"origin/{branch}")
            same = "same as" if t_sha and t_sha == b_sha else "differs from"
            report += f"\norigin/{target} is now {(t_sha or '?')[:10]} ({same} origin/{branch} {(b_sha or '?')[:10]})"
        self._end(step, "ok", report)
        st.stage = "promoted"
        await self._changed(cfg.id)
        if p.queue:
            self._spawn(self.drain(cfg))
        return st

    # ------------------------------------------------------------------ lifecycle
    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        for t in list(self._tasks):
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass


def _log_task_error(t: asyncio.Task) -> None:
    if not t.cancelled() and t.exception() is not None:
        log.error("ship task failed: %r", t.exception(), exc_info=t.exception())


__all__ = ["ShipService", "ShipError", "SubmitResult", "ship_enabled", "unsafe_push_reason", "run_command"]
