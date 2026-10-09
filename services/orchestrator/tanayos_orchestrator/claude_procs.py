"""Find Claude Code sessions the user started themselves (VS Code, terminal) in a project folder.

TanayOS works in the user's real project folders, so two Claude sessions there would edit the same
files at once. Before starting a run, the ship workflow refuses if one is already open."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ClaudeProc:
    pid: int
    cwd: str
    started: str = ""  # e.g. "Tue Oct  6 21:53:12 2026"


def claude_processes() -> list[ClaudeProc]:
    """All running `claude` processes with their working directory (macOS/Linux via lsof)."""
    # Find pids by executable name first: Claude Code renames its process title to its version
    # (lsof shows "2.1.292"), so `lsof -c claude` alone misses it.
    try:
        pids = subprocess.run(["pgrep", "-x", "claude"], capture_output=True, text=True, timeout=5).stdout.split()
        if not pids:
            return []
        out = subprocess.run(["lsof", "-a", "-p", ",".join(pids), "-d", "cwd", "-Fpn"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    procs, pid = [], None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            procs.append(ClaudeProc(pid=pid, cwd=line[1:]))
    return procs


def _started(pid: int) -> str:
    try:
        return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                              capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def external_sessions(project_path: str | Path, exclude_pids: set[int], procs: list[ClaudeProc] | None = None
                      ) -> list[ClaudeProc]:
    """Claude processes working inside project_path that TanayOS didn't start."""
    root = str(Path(project_path).expanduser().resolve())
    found = []
    for p in claude_processes() if procs is None else procs:
        if p.pid in exclude_pids:
            continue
        cwd = str(Path(p.cwd).resolve()) if p.cwd else ""
        if cwd == root or cwd.startswith(root + "/"):
            found.append(ClaudeProc(pid=p.pid, cwd=cwd, started=p.started or _started(p.pid)))
    return found
