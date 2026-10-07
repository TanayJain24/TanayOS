"""Per-project local dev servers (e.g. Pantheon's `npm run dev` on :3000).

- A server already listening on the port (started by the user) is detected and left alone.
- Otherwise `development.command` is started in its own process group, detached from any agent,
  with output in data/devservers/<project>.log. Only servers TanayOS started are ever stopped.
- `open_url` opens the browser with macOS `open`; injectable for tests, and TANAYOS_NO_OPEN=1 disables it.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from tanayos_core.models import ProjectConfig

log = logging.getLogger("tanayos.devserver")

Opener = Callable[[str], Any]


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


def port_listening(port: int, timeout: float = 0.3) -> bool:
    for host, fam in (("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)):
        try:
            with socket.socket(fam, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                if s.connect_ex((host, port)) == 0:
                    return True
        except OSError:
            continue
    return False


def listener_pid(port: int) -> int | None:
    """Best-effort pid of whatever listens on the port (lsof); None if unknown."""
    try:
        p = subprocess.run(["lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
                           capture_output=True, text=True, timeout=3)
        first = p.stdout.split()
        return int(first[0]) if first else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


@dataclass
class _Managed:
    proc: subprocess.Popen
    port: int
    command: str
    log_path: Path


class DevServerManager:
    def __init__(self, data_dir: Path, opener: Opener | None = None) -> None:
        self.dir = Path(data_dir) / "devservers"
        self.opener: Opener = opener or default_opener
        self._managed: dict[str, _Managed] = {}

    @staticmethod
    def port_of(cfg: ProjectConfig) -> int | None:
        return cfg.development.port if cfg.development else None

    @staticmethod
    def url_of(cfg: ProjectConfig) -> str | None:
        port = DevServerManager.port_of(cfg)
        return f"http://localhost:{port}" if port else None

    def _alive(self, project_id: str) -> _Managed | None:
        m = self._managed.get(project_id)
        if m is None:
            return None
        if m.proc.poll() is not None:
            self._managed.pop(project_id, None)
            return None
        return m

    def status(self, cfg: ProjectConfig) -> dict[str, Any]:
        port = self.port_of(cfg)
        m = self._alive(cfg.id)
        listening = bool(port) and port_listening(port)
        if m is not None:
            pid: int | None = m.proc.pid
        else:
            pid = listener_pid(port) if listening and port else None
        return {"running": listening or m is not None, "url": self.url_of(cfg), "pid": pid,
                "managed": m is not None, "listening": listening,
                "log": str(self.dir / f"{cfg.id}.log") if m is not None else None}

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
                stdout=logf, stderr=subprocess.STDOUT, start_new_session=True,  # own process group
            )
        self._managed[cfg.id] = _Managed(proc=proc, port=port, command=cfg.development.command, log_path=log_path)
        log.info("started dev server for %s (pid %s): %s", cfg.id, proc.pid, cfg.development.command)
        return self.status(cfg)

    async def wait_ready(self, cfg: ProjectConfig, timeout: float = 120.0) -> tuple[bool, str]:
        """Poll http://localhost:<port> until it answers with any HTTP status."""
        url = self.url_of(cfg)
        if not url:
            return False, "no development port configured"
        deadline = time.monotonic() + timeout
        last = ""
        async with httpx.AsyncClient(timeout=3.0) as c:
            while time.monotonic() < deadline:
                try:
                    r = await c.get(url)
                    return True, f"{url} answered HTTP {r.status_code}"
                except Exception as exc:  # not up yet
                    last = repr(exc)
                m = self._managed.get(cfg.id)
                if m is not None and m.proc.poll() is not None:
                    self._managed.pop(cfg.id, None)
                    return False, f"dev server exited with code {m.proc.returncode}; see {m.log_path}\n" + self.log_tail(cfg.id)
                await asyncio.sleep(0.5)
        return False, f"{url} did not respond within {int(timeout)}s ({last})\n" + self.log_tail(cfg.id)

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

    async def stop(self, cfg: ProjectConfig) -> dict[str, Any]:
        """Stop the server only if TanayOS started it; a user-started server is left running."""
        m = self._managed.pop(cfg.id, None)
        if m is not None:
            await asyncio.to_thread(self._kill_group, m)
        return self.status(cfg)

    @staticmethod
    def _kill_group(m: _Managed, grace: float = 5.0) -> None:
        if m.proc.poll() is not None:
            return
        try:
            os.killpg(m.proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            m.proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(m.proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                m.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    async def shutdown(self) -> None:
        """Orchestrator shutdown: stop servers TanayOS started; user-started ones are untouched."""
        for pid in list(self._managed):
            m = self._managed.pop(pid)
            await asyncio.to_thread(self._kill_group, m)


__all__ = ["DevServerManager", "default_opener", "port_listening"]
