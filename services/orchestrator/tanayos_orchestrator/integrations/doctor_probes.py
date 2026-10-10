"""System probes for the doctor — every subprocess / HTTP / filesystem touch goes through PROBES so tests can swap
in a fake (doctor_core.PROBES = FakeProbes()). Nothing here changes system state except `spawn`, which only the
explicit Fix actions use (start Ollama / open Docker)."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx


class Probes:
    def run(self, cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
        """(returncode, stdout, stderr). 127 when the program isn't installed, 124 on timeout."""
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
            return p.returncode, p.stdout, p.stderr
        except FileNotFoundError:
            return 127, "", f"{cmd[0]}: not found"
        except subprocess.TimeoutExpired:
            return 124, "", f"{cmd[0]}: timed out after {timeout:g}s"
        except OSError as exc:
            return 126, "", repr(exc)

    def spawn(self, cmd: list[str]) -> bool:
        """Start a detached program (no wait). Only used by explicit Fix actions."""
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return True
        except OSError:
            return False

    def which(self, name: str) -> str | None:
        found = shutil.which(name)
        if found:
            return found
        # launchd jobs start with a bare PATH: look in the usual places too
        for d in ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin"),
                  str(Path.home() / ".claude/local"), "/Applications/Docker.app/Contents/Resources/bin"):
            p = Path(d) / name
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
        return None

    async def http(self, method: str, url: str, *, json: Any = None, headers: dict | None = None,
                   timeout: float = 3.0) -> tuple[int, Any, int]:
        """(status, body(json or text), latency_ms). Raises httpx.HTTPError when unreachable."""
        t0 = time.perf_counter()
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=min(timeout, 2.0))) as c:
            r = await c.request(method, url, json=json, headers=headers)
        ms = int((time.perf_counter() - t0) * 1000)
        try:
            body: Any = r.json()
        except ValueError:
            body = r.text[:2000]
        return r.status_code, body, ms

    def disk_free(self, path: Path) -> tuple[int, int]:
        """(free_bytes, total_bytes) of the volume holding path."""
        p = Path(path)
        while not p.exists() and p != p.parent:
            p = p.parent
        u = shutil.disk_usage(p)
        return u.free, u.total

    def exists(self, path: Path | str) -> bool:
        return Path(path).expanduser().exists()

    def is_dir(self, path: Path | str) -> bool:
        return Path(path).expanduser().is_dir()

    def file_size(self, path: Path | str) -> int | None:
        try:
            return Path(path).stat().st_size
        except OSError:
            return None

    def glob(self, directory: Path | str, pattern: str) -> list[tuple[str, float, int]]:
        """[(path, mtime, size)] matching pattern inside directory."""
        out = []
        d = Path(directory)
        if not d.is_dir():
            return out
        for p in d.glob(pattern):
            try:
                st = p.stat()
            except OSError:
                continue
            out.append((str(p), st.st_mtime, st.st_size))
        return out

    def claude_processes(self) -> list[Any]:
        from ..claude_procs import claude_processes
        return claude_processes()

    def uid(self) -> int:
        return os.getuid()

    def home(self) -> Path:
        return Path.home()

    def read_text(self, path: Path | str, limit: int = 2_000_000) -> str | None:
        try:
            p = Path(path).expanduser()
            if p.stat().st_size > limit:
                return None
            return p.read_text(errors="replace")
        except OSError:
            return None

    def now(self) -> float:
        return time.time()


PROBES = Probes()
