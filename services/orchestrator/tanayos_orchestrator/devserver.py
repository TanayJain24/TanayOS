"""Per-project local dev servers (e.g. Pantheon's `npm run dev` on :3000).

- A server already listening on the port (started by the user) is detected and left alone ("external").
- Otherwise `development.command` is started fully detached (own session / process group, stdin closed, output in
  data/devservers/<project>.log) and recorded in data/devservers/state.json ({pid, port, command, started_at}).
- Orchestrator shutdown does NOT stop them: the orchestrator restarts often and the site must stay up. On startup the
  manager re-adopts every recorded server whose process is still alive (managed=true). Only an explicit Stop /
  Restart kills a managed server (its whole process group); user-started servers are never touched.
- Readiness = an HTTP GET to the exact target URL (path included) answering any status < 500. Next dev compiles a
  route on its first request, so a single GET may legitimately take tens of seconds (long per-request timeout).
  `ensure()` starts the server if needed and returns at once; a background probe does the waiting (its GET also
  warms the route up so the user's real visit is fast) and publishes `devserver.status` events.
- `open_url` opens the browser with macOS `open`; injectable for tests, and TANAYOS_NO_OPEN=1 disables it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import subprocess
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from tanayos_core.models import Event, ProjectConfig

log = logging.getLogger("tanayos.devserver")

Opener = Callable[[str], Any]
Publisher = Callable[[Event], Awaitable[Any]]

READY_TIMEOUT_S = 180.0  # give up (state "failed") after this long without a < 500 answer
REQUEST_TIMEOUT_S = 90.0  # one GET may be held while Next dev compiles the route
ERROR_GRACE_S = 20.0  # a server answering only 5xx for this long is "failed" (compile error) — "Open anyway" still works


def default_opener(url: str) -> bool:
    if os.environ.get("TANAYOS_NO_OPEN", "").lower() in ("1", "true", "yes"):
        log.info("TANAYOS_NO_OPEN set; not opening %s", url)
        return False
    try:
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError as exc:
        log.warning("could not open %s: %r", url, exc)
        return False


def _listening_host(port: int, timeout: float = 0.3) -> str | None:
    for host, fam in (("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)):
        try:
            with socket.socket(fam, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                if s.connect_ex((host, port)) == 0:
                    return host
        except OSError:
            continue
    return None


def port_listening(port: int, timeout: float = 0.3) -> bool:
    return _listening_host(port, timeout) is not None


def listener_pid(port: int) -> int | None:
    """Best-effort pid of whatever listens on the port (lsof); None if unknown."""
    try:
        p = subprocess.run(["lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
                           capture_output=True, text=True, timeout=3)
        first = p.stdout.split()
        return int(first[0]) if first else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def pid_alive(pid: int) -> bool:
    try:  # reap it first if it's our own exited child (a zombie still "exists" for kill(pid, 0))
        done, _ = os.waitpid(pid, os.WNOHANG)
        if done == pid:
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def target_url(base: str, path: str | None) -> str:
    """base (http://localhost:PORT) + an optional path ("/a?b#c"). Anything that would leave the origin is refused."""
    if not path or path == "/":
        return base
    p = path.strip()
    if not p.startswith("/") or p.startswith("//") or "\\" in p or any(ord(ch) < 32 for ch in p):
        raise ValueError(f"invalid path {path!r}: must be a same-site path starting with '/'")
    return base.rstrip("/") + p


# Tools a dev server may shell out to (docker, node, brew python) that aren't on a minimal PATH:
# Docker Desktop keeps its CLI inside the app bundle unless the user installed the symlinks.
EXTRA_PATH = [
    "/opt/homebrew/bin", "/usr/local/bin",
    "/Applications/Docker.app/Contents/Resources/bin", str(Path.home() / ".docker" / "bin"),
    str(Path.home() / ".local" / "bin"),
]


def dev_env() -> dict[str, str]:
    env = dict(os.environ)
    parts = env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join(parts + [p for p in EXTRA_PATH if p not in parts and Path(p).is_dir()])
    return env


@dataclass
class _Managed:
    pid: int
    port: int
    command: str
    log_path: Path
    started_at: float
    proc: subprocess.Popen | None = None  # None when re-adopted after an orchestrator restart
    adopted: bool = False

    def alive(self) -> bool:
        if self.proc is not None:
            return self.proc.poll() is None
        return pid_alive(self.pid)

    def exit_code(self) -> int | None:
        return self.proc.returncode if self.proc is not None else None


@dataclass
class _Probe:
    project_id: str
    url: str
    started: float = field(default_factory=time.monotonic)
    state: str = "starting"  # starting | ready | failed
    detail: str = ""
    log_tail: str | None = None
    task: asyncio.Task | None = None
    ready_at: float | None = None


class DevServerManager:
    def __init__(self, data_dir: Path, opener: Opener | None = None, publish: Publisher | None = None,
                 *, ready_timeout_s: float = READY_TIMEOUT_S, request_timeout_s: float = REQUEST_TIMEOUT_S) -> None:
        self.dir = Path(data_dir) / "devservers"
        self.state_path = self.dir / "state.json"
        self.opener: Opener = opener or default_opener
        self.publish = publish
        self.ready_timeout_s = ready_timeout_s
        self.request_timeout_s = request_timeout_s
        self._managed: dict[str, _Managed] = {}
        self._crashed: dict[str, dict[str, Any]] = {}
        self._probes: dict[tuple[str, str], _Probe] = {}
        self._tasks: set[asyncio.Task] = set()
        self._adopt()

    # ------------------------------------------------------------------ config helpers
    @staticmethod
    def port_of(cfg: ProjectConfig) -> int | None:
        return cfg.development.port if cfg.development else None

    @staticmethod
    def url_of(cfg: ProjectConfig) -> str | None:
        port = DevServerManager.port_of(cfg)
        return f"http://localhost:{port}" if port else None

    # ------------------------------------------------------------------ persistence / adoption
    def _read_state(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.state_path.read_text())
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        data = {pid: {"pid": m.pid, "port": m.port, "command": m.command, "started_at": m.started_at,
                      "log": str(m.log_path)} for pid, m in self._managed.items()}
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2))
            tmp.replace(self.state_path)
        except OSError as exc:
            log.warning("could not write %s: %r", self.state_path, exc)

    def _adopt(self) -> None:
        """Re-adopt servers a previous orchestrator started: process (group leader) still alive => managed."""
        for project_id, e in self._read_state().items():
            try:
                pid, port = int(e["pid"]), int(e["port"])
            except (KeyError, TypeError, ValueError):
                continue
            leader = False
            try:
                leader = os.getpgid(pid) == pid  # we start servers as session leaders; guards against pid reuse
            except (ProcessLookupError, PermissionError, OSError):
                leader = False
            if pid_alive(pid) and leader:
                self._managed[project_id] = _Managed(
                    pid=pid, port=port, command=str(e.get("command", "")),
                    log_path=Path(e.get("log") or self.dir / f"{project_id}.log"),
                    started_at=float(e.get("started_at") or time.time()), adopted=True)
                log.info("re-adopted dev server for %s (pid %s, port %s)", project_id, pid, port)
            else:
                self._crashed[project_id] = {"at": time.time(), "exit_code": None,
                                             "detail": "the dev server stopped while TanayOS was restarting"}
        self._save_state()

    def _alive(self, project_id: str) -> _Managed | None:
        m = self._managed.get(project_id)
        if m is None:
            return None
        if not m.alive():
            self._managed.pop(project_id, None)
            code = m.exit_code()
            self._crashed[project_id] = {"at": time.time(), "exit_code": code,
                                         "detail": f"dev server exited{'' if code is None else f' with code {code}'}"}
            self._save_state()
            return None
        return m

    # ------------------------------------------------------------------ status
    def status(self, cfg: ProjectConfig) -> dict[str, Any]:
        """Process status for the Settings / project page:
        {running, url, pid, managed, listening, state: running|starting|stopped|crashed, started_at, uptime_s,
         log, log_tail?, crashed?}."""
        port = self.port_of(cfg)
        m = self._alive(cfg.id)
        listening = bool(port) and port_listening(port)
        pid: int | None = m.pid if m is not None else (listener_pid(port) if listening and port else None)
        running = listening or m is not None
        crash = None if running else self._crashed.get(cfg.id)
        if listening:
            state = "running"
        elif m is not None:
            state = "starting"
        elif crash:
            state = "crashed"
        else:
            state = "stopped"
        out: dict[str, Any] = {
            "running": running, "url": self.url_of(cfg), "pid": pid, "managed": m is not None,
            "listening": listening, "state": state,
            "started_at": m.started_at if m is not None else None,
            "uptime_s": round(time.time() - m.started_at) if m is not None else None,
            "command": cfg.development.command if cfg.development else None,
            "log": str(self.dir / f"{cfg.id}.log") if (self.dir / f"{cfg.id}.log").exists() else None,
        }
        if crash:
            out["crashed"] = crash
            out["log_tail"] = self.log_tail(cfg.id)
        return out

    # ------------------------------------------------------------------ start / stop
    async def start(self, cfg: ProjectConfig) -> dict[str, Any]:
        """Start the dev server unless something already listens on its port. Doesn't wait for readiness."""
        if not cfg.development or not cfg.development.command or not cfg.development.port:
            raise ValueError(f"project {cfg.id!r} has no `development: {{command, port}}` configured")
        port = cfg.development.port
        if self._alive(cfg.id) is not None or port_listening(port):
            return self.status(cfg)
        path = Path(cfg.path).expanduser()
        if not path.is_dir():
            raise FileNotFoundError(f"project path does not exist: {path}")
        self.dir.mkdir(parents=True, exist_ok=True)
        log_path = self.dir / f"{cfg.id}.log"
        with open(log_path, "ab") as logf:
            logf.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} $ {cfg.development.command}\n".encode())
            logf.flush()
            proc = subprocess.Popen(
                cfg.development.command, shell=True, cwd=str(path), stdin=subprocess.DEVNULL,
                stdout=logf, stderr=subprocess.STDOUT,
                start_new_session=True,  # setsid: own session + process group, survives the orchestrator
                close_fds=True,
                env=dev_env(),
            )
        self._managed[cfg.id] = _Managed(pid=proc.pid, port=port, command=cfg.development.command,
                                         log_path=log_path, started_at=time.time(), proc=proc)
        self._crashed.pop(cfg.id, None)
        self._drop_probes(cfg.id, cancel=False)
        self._save_state()
        log.info("started dev server for %s (pid %s): %s", cfg.id, proc.pid, cfg.development.command)
        info = self.status(cfg)
        await self._publish("server.started", cfg.id, {**info, "url": self.url_of(cfg)})
        return info

    async def stop(self, cfg: ProjectConfig) -> dict[str, Any]:
        """Stop the server only if TanayOS started it; a user-started server is left running."""
        m = self._managed.pop(cfg.id, None)
        self._drop_probes(cfg.id)
        if m is not None:
            self._save_state()
            await asyncio.to_thread(self._kill_group, m)
            self._crashed.pop(cfg.id, None)
            await self._publish("server.stopped", cfg.id, {"url": self.url_of(cfg), "pid": m.pid})
        return self.status(cfg)

    async def restart(self, cfg: ProjectConfig) -> dict[str, Any]:
        if self._alive(cfg.id) is None and self.port_of(cfg) and port_listening(self.port_of(cfg) or 0):
            raise ValueError("the dev server was started outside TanayOS; restart it where it runs")
        await self.stop(cfg)
        await self.start(cfg)
        return await self.ensure(cfg)

    @staticmethod
    def _kill_group(m: _Managed, grace: float = 5.0) -> None:
        if not m.alive():
            return
        try:
            os.killpg(m.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        end = time.monotonic() + grace
        while time.monotonic() < end and (m.alive() or _group_alive(m.pid)):
            time.sleep(0.1)
        if m.alive() or _group_alive(m.pid):
            try:
                os.killpg(m.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            end = time.monotonic() + 2
            while time.monotonic() < end and m.alive():
                time.sleep(0.05)

    def kill_all(self) -> None:
        """Kill every managed server (tests / explicit cleanup only — never called on orchestrator shutdown)."""
        for pid in list(self._managed):
            self._kill_group(self._managed.pop(pid))
        self._save_state()

    async def shutdown(self) -> None:
        """Orchestrator shutdown: managed servers KEEP RUNNING (re-adopted on the next start); only probes stop."""
        for t in list(self._tasks):
            t.cancel()
        for t in list(self._tasks):
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._save_state()

    # ------------------------------------------------------------------ readiness
    def _drop_probes(self, project_id: str, cancel: bool = True) -> None:
        for key in [k for k in self._probes if k[0] == project_id]:
            p = self._probes.pop(key)
            if cancel and p.task is not None and not p.task.done():
                p.task.cancel()

    def _probe_view(self, cfg: ProjectConfig, p: _Probe, path: str | None) -> dict[str, Any]:
        m = self._managed.get(cfg.id)
        out: dict[str, Any] = {"project_id": cfg.id, "state": p.state, "url": p.url, "path": path or "/",
                               "detail": p.detail, "elapsed_s": round(time.monotonic() - p.started, 1),
                               "managed": m is not None, "pid": m.pid if m else None,
                               "started_at": m.started_at if m else None}
        if p.state == "failed":
            out["log_tail"] = p.log_tail if p.log_tail is not None else self.log_tail(cfg.id)
        return out

    async def ensure(self, cfg: ProjectConfig, path: str | None = None, *, start: bool = True) -> dict[str, Any]:
        """Make the site come up: start the server if it's down (start=True), then probe the target URL in the
        background. Returns at once: {state: ready|starting|failed|stopped, url, path, detail, log_tail?, ...}."""
        base = self.url_of(cfg)
        if not base or not cfg.development:
            return {"project_id": cfg.id, "state": "failed", "url": None, "path": path or "/",
                    "detail": f"project {cfg.id!r} has no `development: {{command, port}}` configured",
                    "log_tail": ""}
        url = target_url(base, path)  # ValueError -> 400 at the API
        port = cfg.development.port or 0
        key = (cfg.id, url)
        p = self._probes.get(key)
        listening = port_listening(port)
        m = self._alive(cfg.id)
        if p is not None:
            if p.state == "starting" and p.task is not None and not p.task.done():
                return self._probe_view(cfg, p, path)
            if p.state == "ready" and listening:
                return self._probe_view(cfg, p, path)
            if p.state == "failed" and not start and (m is not None or listening):
                return self._probe_view(cfg, p, path)
            self._probes.pop(key, None)
        if not listening and m is None:
            if not start:
                st = self.status(cfg)
                out = {"project_id": cfg.id, "state": "failed" if st["state"] == "crashed" else "stopped",
                       "url": url, "path": path or "/", "managed": False, "pid": None, "started_at": None,
                       "detail": (st.get("crashed") or {}).get("detail", "the dev server is not running")}
                if st["state"] == "crashed":
                    out["log_tail"] = st.get("log_tail", "")
                return out
            if not cfg.development.command:
                return {"project_id": cfg.id, "state": "failed", "url": url, "path": path or "/",
                        "detail": "nothing listens on the port and no development command is configured",
                        "log_tail": ""}
            try:
                await self.start(cfg)
            except (ValueError, OSError) as exc:
                return {"project_id": cfg.id, "state": "failed", "url": url, "path": path or "/",
                        "detail": f"could not start the dev server: {exc}", "log_tail": self.log_tail(cfg.id)}
        p = _Probe(project_id=cfg.id, url=url, detail="starting the dev server" if m is None and not listening
                   else "compiling" if listening else "waiting for the dev server to listen")
        self._probes[key] = p
        if listening and await self._quick_ok(url, port):
            p.state, p.ready_at, p.detail = "ready", time.monotonic(), "ready"
            return self._probe_view(cfg, p, path)
        p.task = asyncio.create_task(self._wait(cfg, p, path))
        self._tasks.add(p.task)
        p.task.add_done_callback(self._tasks.discard)
        await self._publish_status(cfg, p, path)
        return self._probe_view(cfg, p, path)

    async def probe_status(self, cfg: ProjectConfig, path: str | None = None) -> dict[str, Any]:
        """Same shape as ensure(); never starts a process (a stopped server reports state "stopped")."""
        return await self.ensure(cfg, path, start=False)

    async def wait_probe(self, cfg: ProjectConfig, path: str | None = None,
                         timeout: float | None = None) -> dict[str, Any]:
        """ensure() and wait until it settles (ready / failed) or `timeout` passes."""
        info = await self.ensure(cfg, path)
        if info["state"] != "starting":
            return info
        p = self._probes.get((cfg.id, info["url"]))
        if p is not None and p.task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(p.task), timeout)
            except asyncio.TimeoutError:
                return {**self._probe_view(cfg, p, path), "state": "failed",
                        "detail": f"{p.url} did not respond within {int(timeout or 0)}s",
                        "log_tail": self.log_tail(cfg.id)}
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            return self._probe_view(cfg, p, path)
        return info

    async def wait_ready(self, cfg: ProjectConfig, timeout: float = 120.0) -> tuple[bool, str]:
        """Back-compat: ensure + wait -> (ok, detail)."""
        info = await self.wait_probe(cfg, None, timeout)
        if info["state"] == "ready":
            return True, info.get("detail") or f"{info['url']} is ready"
        tail = info.get("log_tail") or ""
        return False, (info.get("detail") or "dev server not ready") + (f"\n{tail}" if tail else "")

    @staticmethod
    def _probe_url(url: str, port: int) -> str:
        host = _listening_host(port)
        if host is None:
            return url
        parts = urlsplit(url)
        netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        return parts._replace(netloc=netloc).geturl()

    async def _quick_ok(self, url: str, port: int, timeout: float = 2.0) -> bool:
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.get(self._probe_url(url, port), headers={"Host": urlsplit(url).netloc})
                return r.status_code < 500
        except Exception:
            return False

    async def _wait(self, cfg: ProjectConfig, p: _Probe, path: str | None) -> None:
        port = cfg.development.port if cfg.development else 0
        deadline = p.started + self.ready_timeout_s
        first_5xx: float | None = None
        last = ""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(self.request_timeout_s, connect=3.0)) as c:
                while time.monotonic() < deadline:
                    m = self._alive(cfg.id)
                    listening = bool(port) and port_listening(port)
                    if m is None and not listening:
                        crash = self._crashed.get(cfg.id)
                        p.state = "failed"
                        p.detail = (crash or {}).get("detail") or "the dev server stopped"
                        p.log_tail = self.log_tail(cfg.id)
                        await self._publish_status(cfg, p, path)
                        return
                    if not listening:
                        p.detail = "starting the dev server"
                        await asyncio.sleep(0.5)
                        continue
                    if p.detail != "compiling":
                        p.detail = "compiling"
                        await self._publish_status(cfg, p, path)
                    remaining = max(1.0, deadline - time.monotonic())
                    try:
                        r = await c.get(self._probe_url(p.url, port), headers={"Host": urlsplit(p.url).netloc},
                                        timeout=httpx.Timeout(min(self.request_timeout_s, remaining), connect=3.0))
                        if r.status_code < 500:
                            p.state, p.ready_at = "ready", time.monotonic()
                            p.detail = f"{p.url} answered HTTP {r.status_code}"
                            await self._publish_status(cfg, p, path)
                            return
                        last = f"HTTP {r.status_code}"
                        first_5xx = first_5xx or time.monotonic()
                        if time.monotonic() - first_5xx > ERROR_GRACE_S:
                            p.state = "failed"
                            p.detail = f"{p.url} keeps answering {last} (compile or runtime error?)"
                            p.log_tail = self.log_tail(cfg.id)
                            await self._publish_status(cfg, p, path)
                            return
                    except httpx.HTTPError as exc:
                        last = repr(exc)
                    await asyncio.sleep(1.0)
            p.state = "failed"
            p.detail = f"{p.url} did not respond within {int(self.ready_timeout_s)}s ({last})"
            p.log_tail = self.log_tail(cfg.id)
            await self._publish_status(cfg, p, path)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never leave a probe stuck in "starting"
            p.state, p.detail, p.log_tail = "failed", f"readiness check crashed: {exc!r}", self.log_tail(cfg.id)
            await self._publish_status(cfg, p, path)

    # ------------------------------------------------------------------ misc
    async def _publish(self, type_: str, project_id: str, data: dict[str, Any]) -> None:
        if self.publish is None:
            return
        try:
            await self.publish(Event(type=type_, project_id=project_id, data=data))  # type: ignore[arg-type]
        except Exception as exc:
            log.warning("publish %s failed: %r", type_, exc)

    async def _publish_status(self, cfg: ProjectConfig, p: _Probe, path: str | None) -> None:
        await self._publish("devserver.status", cfg.id, self._probe_view(cfg, p, path))

    def log_tail(self, project_id: str, lines: int = 20) -> str:
        p = self.dir / f"{project_id}.log"
        try:
            return "\n".join(p.read_text(errors="replace").splitlines()[-lines:])
        except OSError:
            return ""

    def open_url(self, url: str) -> None:
        try:
            self.opener(url)
        except Exception as exc:
            log.warning("opener failed for %s: %r", url, exc)


__all__ = ["DevServerManager", "default_opener", "port_listening", "target_url", "pid_alive"]
