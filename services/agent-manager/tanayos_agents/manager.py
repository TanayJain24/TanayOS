"""Runs Claude Code agents in PTYs (optionally inside dedicated git worktrees) and streams their
output onto the EventBus."""
from __future__ import annotations

import asyncio
import codecs
import fcntl
import json
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import termios
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tanayos_core import Agent, AgentStatus, Event, EventBus, ProjectConfig
from tanayos_core.models import AgentProgress, now

from . import git as g
from .config import AgentSettings, slugify
from .progress import MAJOR, NONE, ProgressTracker
from .render import DIM, RESET, StreamRenderer, crlf

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
ACTIVE = {AgentStatus.QUEUED, AgentStatus.STARTING, AgentStatus.RUNNING, AgentStatus.WAITING}
FINISHED = {AgentStatus.COMPLETED, AgentStatus.FAILED, AgentStatus.STOPPED}
# The ship workflow asks Claude to end with a ```ship-report JSON block; it's parsed by the orchestrator
# from the raw result (agent.completed data.result) and stripped from Agent.summary for display.
_SHIP_REPORT = re.compile(r"\n?```[ \t]*(?:json[ \t]+)?ship-report[^\n]*\n.*?(?:```|\Z)", re.DOTALL | re.IGNORECASE)


def strip_ship_report(text: str) -> str:
    out = _SHIP_REPORT.sub("", text or "").strip()
    if out or not text:
        return out
    return "Done (see the report)."


class AgentError(RuntimeError):
    pass


class AgentConflictError(AgentError):
    """Another active agent already owns that working directory."""


@dataclass
class _Record:
    agent: Agent
    user_prompt: str
    skill_context: str = ""
    workspace_note: str = ""
    project: dict = field(default_factory=dict)
    repo_root: str | None = None
    base_sha: str | None = None
    created_worktree: bool = False
    worktree_removed: bool = False
    buffer: deque = field(default_factory=deque)
    next_seq: int = 0

    def to_json(self) -> dict:
        return {
            "agent": self.agent.model_dump(mode="json"),
            "user_prompt": self.user_prompt,
            "skill_context": self.skill_context,
            "workspace_note": self.workspace_note,
            "project": self.project,
            "repo_root": self.repo_root,
            "base_sha": self.base_sha,
            "created_worktree": self.created_worktree,
            "worktree_removed": self.worktree_removed,
        }


@dataclass
class _Run:
    proc: asyncio.subprocess.Process
    master_fd: int
    queue: asyncio.Queue
    renderer: StreamRenderer = field(default_factory=StreamRenderer)
    stopping: bool = False
    task: asyncio.Task | None = None
    log_f: Any = None
    raw_f: Any = None
    linebuf: str = ""
    tracker: ProgressTracker = field(default_factory=ProgressTracker)
    progress_published_at: float = 0.0
    progress_dirty: bool = False
    decoder: Any = field(default_factory=lambda: codecs.getincrementaldecoder("utf-8")(errors="replace"))


def _resolve_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "claude"
    if name == "claude" and fallback.exists():
        return str(fallback)
    return name


class ClaudeAgentManager:
    def __init__(self, bus: EventBus, data_dir: Path, settings: AgentSettings | None = None) -> None:
        self.bus = bus
        self.data_dir = Path(data_dir)
        self.agents_dir = self.data_dir / "agents"
        self.agents_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.agents_dir / "state.json"
        self.settings = settings or AgentSettings.from_env()
        self._records: dict[str, _Record] = {}
        self._runs: dict[str, _Run] = {}
        self._lock: asyncio.Lock | None = None
        self._help_text: str | None = None
        self._load_state()

    # ------------------------------------------------------------------ persistence
    def _load_state(self) -> None:
        if not self.state_file.exists():
            return
        try:
            data = json.loads(self.state_file.read_text())
        except (OSError, json.JSONDecodeError):
            return
        changed = False
        for item in data.get("agents", []):
            try:
                agent = Agent.model_validate(item["agent"])
            except Exception:
                continue
            rec = _Record(agent=agent, user_prompt=item.get("user_prompt", agent.task),
                          skill_context=item.get("skill_context", ""),
                          workspace_note=item.get("workspace_note", ""), project=item.get("project") or {},
                          repo_root=item.get("repo_root"), base_sha=item.get("base_sha"),
                          created_worktree=bool(item.get("created_worktree")),
                          worktree_removed=bool(item.get("worktree_removed")))
            rec.buffer = deque(maxlen=self.settings.buffer_chunks)
            if agent.status in ACTIVE:
                # We don't reattach to orphaned processes after an orchestrator restart.
                agent.status = AgentStatus.STOPPED
                agent.finished_at = agent.finished_at or now()
                agent.summary = agent.summary or "Stopped: TanayOS restarted while this agent was running."
                agent.process_id = None
                changed = True
            log = self._log_path(agent.id)
            if log.exists():  # replay the tail of the log so the UI still shows something
                try:
                    with open(log, "rb") as f:
                        f.seek(max(0, log.stat().st_size - 256 * 1024))
                        rec.buffer.append(f.read().decode("utf-8", errors="replace"))
                    rec.next_seq = 1
                except OSError:
                    pass
            self._records[agent.id] = rec
        if changed:
            self._save_state()

    def _save_state(self) -> None:
        payload = {"version": 1, "agents": [r.to_json() for r in self._records.values()]}
        tmp = self.state_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=1))
        os.replace(tmp, self.state_file)

    def _log_path(self, agent_id: str) -> Path:
        return self.agents_dir / f"{agent_id}.log"

    def _raw_path(self, agent_id: str) -> Path:
        return self.agents_dir / f"{agent_id}.raw.jsonl"

    # ------------------------------------------------------------------ events
    async def _publish(self, type_: str, rec: _Record, data: dict | None = None) -> None:
        a = rec.agent
        await self.bus.publish(Event(type=type_, project_id=a.project_id, agent_id=a.id,
                                     task_id=a.task_id, data=data or {}))

    async def _set_status(self, rec: _Record, status: AgentStatus, exit_code: int | None = None) -> None:
        rec.agent.status = status
        if exit_code is not None:
            rec.agent.exit_code = exit_code
        self._save_state()
        data: dict[str, Any] = {"status": status.value}
        if exit_code is not None:
            data["exit_code"] = exit_code
        await self._publish("agent.status", rec, data)

    async def _emit(self, rec: _Record, run: _Run | None, chunk: str) -> None:
        if not chunk:
            return
        seq = rec.next_seq
        rec.next_seq += 1
        rec.buffer.append(chunk)
        if run and run.log_f:
            run.log_f.write(chunk)
            run.log_f.flush()
        await self._publish("agent.output", rec, {"chunk": chunk, "seq": seq})

    # ------------------------------------------------------------------ public API
    async def start(self, *, project: ProjectConfig, prompt: str, task_id: str | None = None,
                    skill_context: str = "", use_worktree: bool = True, workspace_note: str = "") -> Agent:
        """workspace_note: extra instructions appended to the prompt's Workspace section (the ship
        workflow uses it for the todo/subagent/ship-report instructions and pre-existing changes)."""
        path = Path(project.path).expanduser()
        if not path.is_dir():
            raise FileNotFoundError(f"project path does not exist: {path}")
        path = path.resolve()
        agent = Agent(project_id=project.id, task_id=task_id, working_directory=str(path),
                      status=AgentStatus.STARTING, task=prompt, model=self.settings.model)
        rec = _Record(agent=agent, user_prompt=prompt, skill_context=skill_context,
                      workspace_note=workspace_note, project=project.model_dump(mode="json"),
                      buffer=deque(maxlen=self.settings.buffer_chunks))
        gb = self.settings.git_bin
        async with self._get_lock():
            root = await asyncio.to_thread(g.repo_root, path, gb)
            if root and use_worktree:
                wt = await asyncio.to_thread(g.create_worktree, root, slugify(prompt), gb)
                rel = path.relative_to(root) if path != root else Path(".")
                agent.working_directory = str((wt.path / rel).resolve())
                agent.worktree_path = str(wt.path)
                agent.git_branch = wt.branch
                rec.repo_root, rec.base_sha, rec.created_worktree = str(root), wt.base_sha, True
            else:
                self._check_conflict(agent.working_directory, exclude=agent.id)
                if root:
                    rec.repo_root = str(root)
                    rec.base_sha = await asyncio.to_thread(g.head_sha, path, gb)
                    agent.git_branch = await asyncio.to_thread(g.current_branch, path, gb)
            self._records[agent.id] = rec
            self._save_state()
        await self._set_status(rec, AgentStatus.STARTING)
        await self._launch(rec)
        return agent

    async def stop(self, agent_id: str) -> Agent:
        rec = self._require(agent_id)
        run = self._runs.get(agent_id)
        if run is None or run.proc.returncode is not None:
            if run is not None and run.task:
                await asyncio.shield(run.task)
            if rec.agent.status in ACTIVE:
                rec.agent.finished_at = now()
                await self._set_status(rec, AgentStatus.STOPPED)
            return rec.agent
        run.stopping = True
        self._signal(run, signal.SIGTERM)
        try:
            await asyncio.wait_for(asyncio.shield(run.task), timeout=self.settings.stop_grace_s)
        except asyncio.TimeoutError:
            self._signal(run, signal.SIGKILL)
            await asyncio.shield(run.task)
        return rec.agent

    async def restart(self, agent_id: str) -> Agent:
        rec = self._require(agent_id)
        if agent_id in self._runs:
            await self.stop(agent_id)
        if rec.worktree_removed or not Path(rec.agent.working_directory).is_dir():
            raise AgentError(f"working directory for {agent_id} no longer exists")
        async with self._get_lock():
            self._check_conflict(rec.agent.working_directory, exclude=agent_id)
            a = rec.agent
            a.status = AgentStatus.STARTING
            a.started_at = a.finished_at = None
            a.exit_code = a.summary = a.process_id = None
            self._save_state()
        await self._emit(rec, None, crlf(f"\n{DIM}──────── restart ────────{RESET}\n"))
        await self._set_status(rec, AgentStatus.STARTING)
        await self._launch(rec)
        return rec.agent

    async def send_input(self, agent_id: str, text: str) -> None:
        """Write raw text to the agent's PTY (include "\\r" for Enter). Note: agents run in print
        mode (-p), so Claude itself doesn't read stdin; this mostly matters for subprocess
        prompts and Ctrl-C ("\\x03")."""
        self._require(agent_id)
        run = self._runs.get(agent_id)
        if run is None or run.proc.returncode is not None:
            raise AgentError(f"agent {agent_id} is not running")
        os.write(run.master_fd, text.encode())

    def get(self, agent_id: str) -> Agent | None:
        rec = self._records.get(agent_id)
        return rec.agent if rec else None

    def list(self) -> list[Agent]:
        return [r.agent for r in self._records.values()]

    def output(self, agent_id: str, since: int = 0) -> list[str]:
        return self.output_page(agent_id, since)[0]

    def output_page(self, agent_id: str, since: int = 0) -> tuple[list[str], int]:
        """(chunks with seq >= since, next seq). Chunks evicted from the ring buffer are skipped."""
        rec = self._records.get(agent_id)
        if rec is None:
            return [], 0
        base = rec.next_seq - len(rec.buffer)
        start = max(0, since - base)
        return list(rec.buffer)[start:], rec.next_seq

    async def diff(self, agent_id: str) -> str:
        rec = self._require(agent_id)
        if not rec.repo_root or rec.worktree_removed:
            return ""
        path = Path(rec.agent.worktree_path or rec.agent.working_directory)
        if not path.is_dir():
            return ""
        return await asyncio.to_thread(g.diff_against, path, rec.base_sha, self.settings.git_bin)

    async def cleanup_worktree(self, agent_id: str, *, force: bool = False,
                               delete_branch: bool = False) -> Agent:
        """Remove the worktree TanayOS created for a finished agent. Refuses if the agent is still
        active, if the worktree wasn't created by TanayOS, or (unless force=True) if it has
        uncommitted/untracked changes. The branch is kept unless delete_branch=True."""
        rec = self._require(agent_id)
        a = rec.agent
        if a.status not in FINISHED or agent_id in self._runs:
            raise AgentError(f"agent {agent_id} is not finished ({a.status.value})")
        if not (rec.created_worktree and a.worktree_path and rec.repo_root):
            raise AgentError(f"agent {agent_id} has no TanayOS-created worktree")
        if rec.worktree_removed:
            return a
        root, path = Path(rec.repo_root), Path(a.worktree_path)
        gb = self.settings.git_bin
        # Safety comes from our own records (created_worktree + recorded path/branch in state.json),
        # plus git agreeing it's a linked worktree on that branch — never from naming conventions.
        if path.exists() and not await asyncio.to_thread(g.is_linked_worktree, root, path, a.git_branch, gb):
            raise AgentError(f"refusing to remove {path}: git doesn't list it as a linked worktree on "
                             f"branch {a.git_branch}")
        if any(r.agent.id != agent_id and r.agent.status in ACTIVE and r.agent.worktree_path == a.worktree_path
               for r in self._records.values()):
            raise AgentConflictError(f"another active agent uses {path}")
        if path.exists() and not force and await asyncio.to_thread(g.worktree_dirty, path, gb):
            raise AgentError(f"worktree {path} has uncommitted changes; pass force=True to discard")
        await asyncio.to_thread(g.remove_worktree, root, path, gb,
                                a.git_branch if delete_branch else None)
        rec.worktree_removed = True
        self._save_state()
        return a

    async def shutdown(self) -> None:
        """Stop every running agent (call from the orchestrator's lifespan shutdown)."""
        await asyncio.gather(*(self.stop(aid) for aid in list(self._runs)), return_exceptions=True)

    # ------------------------------------------------------------------ internals
    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def _require(self, agent_id: str) -> _Record:
        rec = self._records.get(agent_id)
        if rec is None:
            raise KeyError(f"unknown agent {agent_id}")
        return rec

    def _check_conflict(self, workdir: str, exclude: str) -> None:
        wd = str(Path(workdir).resolve())
        for r in self._records.values():
            if r.agent.id == exclude or r.agent.status not in ACTIVE:
                continue
            if str(Path(r.agent.working_directory).resolve()) == wd:
                raise AgentConflictError(f"agent {r.agent.id} is already running in {wd}")

    def _compose_prompt(self, rec: _Record) -> str:
        parts = []
        if rec.skill_context.strip():
            parts.append("## Project context and skills\n\n" + rec.skill_context.strip())
        if rec.created_worktree:
            parts.append("## Workspace\n\nYou are working in an isolated git worktree on branch "
                         f"`{rec.agent.git_branch}`. Keep changes inside this directory. Do not push.")
        elif rec.repo_root and rec.agent.git_branch:
            # In-place run (no worktree): the user's own checkout, e.g. Pantheon on `staging`.
            b = rec.agent.git_branch
            parts.append(
                "## Workspace\n\n"
                f"Work in place on the current branch (`{b}`); don't create or switch branches. "
                "Commit when done with a normal commit message. Do NOT push: the user will be asked "
                "before any push. Follow the repository's CLAUDE.md."
            )
        if rec.workspace_note.strip():
            if parts and parts[-1].startswith("## Workspace"):
                parts[-1] += "\n\n" + rec.workspace_note.strip()
            else:
                parts.append("## Workspace\n\n" + rec.workspace_note.strip())
        if not parts:
            return rec.user_prompt
        parts.append("## Task\n\n" + rec.user_prompt.strip())
        return "\n\n".join(parts)

    def _claude_help(self, binary: str) -> str:
        if self._help_text is None:
            try:
                p = subprocess.run([binary, "--help"], capture_output=True, text=True, timeout=15)
                self._help_text = p.stdout + p.stderr
            except (OSError, subprocess.TimeoutExpired):
                self._help_text = ""
        return self._help_text

    def build_command(self, rec: _Record) -> list[str]:
        s = self.settings
        binary = _resolve_bin(s.claude_bin)
        cmd = [binary, "-p", "--output-format", "stream-json", "--verbose",
               "--permission-mode", s.permission_mode]
        if s.model:
            cmd += ["--model", s.model]
        if s.permission_prompts and "--permission-prompts" in self._claude_help(binary):
            cmd += ["--permission-prompts", s.permission_prompts]
        cmd += s.extra_args
        if s.allowed_tools:
            cmd += ["--allowedTools", *s.allowed_tools]  # variadic: must be last before "--"
        cmd += ["--", self._compose_prompt(rec)]
        assert not any(c.startswith("--dangerously") for c in cmd[:-1])
        return cmd

    async def _launch(self, rec: _Record) -> None:
        a = rec.agent
        cmd = await asyncio.to_thread(self.build_command, rec)
        master, slave = pty.openpty()
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ,
                        struct.pack("HHHH", self.settings.rows, self.settings.cols, 0, 0))
        except OSError:
            pass
        env = os.environ.copy()
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"):
            env.pop(k, None)  # don't look like a nested Claude Code session
        env.update(TERM="xterm-256color", COLUMNS=str(self.settings.cols), LINES=str(self.settings.rows),
                   TANAYOS_AGENT_ID=a.id)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=slave, stdout=slave, stderr=slave, cwd=a.working_directory, env=env,
                start_new_session=True)
        except OSError as exc:
            os.close(master)
            os.close(slave)
            a.finished_at = now()
            a.summary = f"failed to launch {cmd[0]}: {exc}"
            await self._emit(rec, None, crlf(f"\x1b[31m{a.summary}{RESET}\n"))
            await self._set_status(rec, AgentStatus.FAILED, 127)
            await self._publish("agent.failed", rec, {"exit_code": 127, "error": a.summary})
            return
        os.close(slave)
        os.set_blocking(master, False)
        a.progress = AgentProgress()
        run = _Run(proc=proc, master_fd=master, queue=asyncio.Queue(), tracker=ProgressTracker(a.progress))
        run.log_f = open(self._log_path(a.id), "a", encoding="utf-8")
        run.raw_f = open(self._raw_path(a.id), "a", encoding="utf-8")
        self._runs[a.id] = run
        loop = asyncio.get_running_loop()
        loop.add_reader(master, self._on_readable, run)
        a.process_id = proc.pid
        a.started_at = now()
        a.status = AgentStatus.RUNNING
        self._save_state()
        await self._publish("agent.started", rec, {
            "pid": proc.pid, "working_directory": a.working_directory, "worktree_path": a.worktree_path,
            "git_branch": a.git_branch, "task": a.task,
            "command": [c if i < len(cmd) - 1 else "<prompt>" for i, c in enumerate(cmd)]})
        await self._set_status(rec, AgentStatus.RUNNING)
        run.task = asyncio.create_task(self._pump(rec, run))

    def _on_readable(self, run: _Run) -> None:
        try:
            data = os.read(run.master_fd, 65536)
        except BlockingIOError:
            return
        except OSError:  # EIO: slave side closed
            data = b""
        if not data:
            asyncio.get_running_loop().remove_reader(run.master_fd)
        run.queue.put_nowait(data or None)

    async def _handle_text(self, rec: _Record, run: _Run, text: str, final: bool = False) -> None:
        run.linebuf += text
        while "\n" in run.linebuf:
            line, run.linebuf = run.linebuf.split("\n", 1)
            line = line.rstrip("\r")
            run.raw_f.write(line + "\n")
            await self._emit(rec, run, run.renderer.render_line(line))
            await self._track(rec, run, line)
        if final and run.linebuf.strip():
            line, run.linebuf = run.linebuf.rstrip("\r"), ""
            run.raw_f.write(line + "\n")
            await self._emit(rec, run, run.renderer.render_line(line))
            await self._track(rec, run, line)
        run.raw_f.flush()

    async def _track(self, rec: _Record, run: _Run, line: str) -> None:
        level = run.tracker.feed_line(line)
        if level == NONE:
            return
        if level == MAJOR:  # todo / subagent change: always publish (and persist)
            self._save_state()
            await self._publish_progress(rec, run)
        elif time.monotonic() - run.progress_published_at >= self.settings.progress_interval_s:
            await self._publish_progress(rec, run)
        else:
            run.progress_dirty = True

    async def _publish_progress(self, rec: _Record, run: _Run) -> None:
        run.progress_dirty = False
        run.progress_published_at = time.monotonic()
        await self._publish("agent.progress", rec, rec.agent.progress.model_dump(mode="json"))

    async def _flush_progress(self, rec: _Record, run: _Run, force: bool = False) -> None:
        if run.progress_dirty and (force or time.monotonic() - run.progress_published_at
                                   >= self.settings.progress_interval_s):
            await self._publish_progress(rec, run)

    async def _pump(self, rec: _Record, run: _Run) -> None:
        a = rec.agent
        wait_task = asyncio.create_task(run.proc.wait())
        exited_at: float | None = None
        result_at: float | None = None
        reaped_after_result = False
        try:
            while True:
                try:
                    data = await asyncio.wait_for(run.queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    await self._flush_progress(rec, run)
                    if run.renderer.result and not wait_task.done() and not run.stopping:
                        # Claude printed its final result but the process lingers (e.g. it left
                        # `npm run dev` running as a background task). The work is done: end it.
                        result_at = result_at or time.monotonic()
                        if time.monotonic() - result_at > self.settings.result_grace_s and not reaped_after_result:
                            reaped_after_result = True
                            self._signal(run, signal.SIGTERM)
                    if wait_task.done():
                        exited_at = exited_at or time.monotonic()
                        if time.monotonic() - exited_at > 2.0:  # a grandchild holds the PTY open
                            break
                    continue
                if data is None:
                    break
                await self._handle_text(rec, run, run.decoder.decode(data))
                await self._flush_progress(rec, run)
            await self._handle_text(rec, run, run.decoder.decode(b"", final=True), final=True)
            rc = await wait_task
            if reaped_after_result and not (run.renderer.result or {}).get("is_error"):
                rc = 0  # finished normally; we only cleaned up what it left running
            if run.tracker.finish("completed" if rc == 0 and not run.stopping else "failed") != NONE:
                run.progress_dirty = True
            await self._flush_progress(rec, run, force=True)
        finally:
            try:
                asyncio.get_running_loop().remove_reader(run.master_fd)
            except Exception:
                pass
            try:
                os.close(run.master_fd)
            except OSError:
                pass
            for f in (run.log_f, run.raw_f):
                try:
                    f.close()
                except Exception:
                    pass
            self._runs.pop(a.id, None)

        result = run.renderer.result or {}
        a.finished_at = now()
        a.process_id = None
        info: dict[str, Any] = {"exit_code": rc}
        for k in ("total_cost_usd", "usage", "duration_ms", "num_turns", "session_id", "subtype"):
            if k in result:
                info[k] = result[k]
        if result.get("permission_denials"):
            info["permission_denials"] = len(result["permission_denials"])
        if result.get("result"):
            info["result"] = result["result"]  # raw text, incl. any ship-report block
            a.summary = strip_ship_report(str(result["result"]))
        if run.stopping:
            a.summary = a.summary or "Stopped by user."
            await self._set_status(rec, AgentStatus.STOPPED, rc)
        elif rc == 0 and not result.get("is_error"):
            await self._set_status(rec, AgentStatus.COMPLETED, rc)
            await self._publish("agent.completed", rec, {"summary": a.summary, **info})
        else:
            if not a.summary:
                tail = _ANSI.sub("", "".join(list(rec.buffer)[-5:])).replace("\r", "").strip()
                a.summary = f"Claude Code exited with code {rc}. " + tail[-500:]
            await self._set_status(rec, AgentStatus.FAILED, rc)
            await self._publish("agent.failed", rec, {"error": a.summary, **info})

    @staticmethod
    def _signal(run: _Run, sig: int) -> None:
        try:
            os.killpg(run.proc.pid, sig)  # start_new_session => pgid == pid; kills tool subprocesses too
        except (ProcessLookupError, PermissionError):
            try:
                run.proc.send_signal(sig)
            except ProcessLookupError:
                pass
