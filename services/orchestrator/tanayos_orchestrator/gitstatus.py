"""Git status per project, by shelling out to git (system git is 2.15: no `branch --show-current`)."""
from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path

from tanayos_core.models import GitStatus


def _git(path: Path, *args: str, timeout: float = 5.0) -> tuple[int, str]:
    try:
        p = subprocess.run(
            ["git", *args], cwd=str(path), capture_output=True, text=True, timeout=timeout,
        )
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def compute_git_status(path_str: str) -> GitStatus:
    path = Path(path_str).expanduser()
    if not path.is_dir():
        return GitStatus(is_repo=False)
    rc, inside = _git(path, "rev-parse", "--is-inside-work-tree")
    if rc != 0 or inside != "true":
        return GitStatus(is_repo=False)

    rc, branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD")
    if rc != 0 or not branch:  # unborn branch (repo with no commits yet)
        rc, branch = _git(path, "symbolic-ref", "--short", "HEAD")
    branch = branch if rc == 0 and branch else None

    rc, porcelain = _git(path, "status", "--porcelain")
    changed = len([ln for ln in porcelain.splitlines() if ln.strip()]) if rc == 0 else 0

    rc, last = _git(path, "log", "-1", "--format=%s")
    last_commit = last if rc == 0 and last else None

    ahead = behind = 0
    rc, counts = _git(path, "rev-list", "--left-right", "--count", "HEAD...@{u}")
    if rc == 0 and counts:
        parts = counts.split()
        if len(parts) == 2:
            try:
                ahead, behind = int(parts[0]), int(parts[1])
            except ValueError:
                pass

    return GitStatus(
        is_repo=True, branch=branch, changed_files=changed, ahead=ahead, behind=behind, last_commit=last_commit,
    )


class GitStatusCache:
    def __init__(self, ttl_s: float = 10.0) -> None:
        self.ttl_s = ttl_s
        self._cache: dict[str, tuple[float, GitStatus]] = {}

    def invalidate(self, path: str | None = None) -> None:
        if path is None:
            self._cache.clear()
        else:
            self._cache.pop(path, None)

    async def get(self, path: str) -> GitStatus:
        hit = self._cache.get(path)
        if hit and time.monotonic() - hit[0] < self.ttl_s:
            return hit[1]
        try:
            status = await asyncio.to_thread(compute_git_status, path)
        except Exception:
            status = GitStatus(is_repo=False)
        self._cache[path] = (time.monotonic(), status)
        return status

    async def get_many(self, paths: list[str]) -> dict[str, GitStatus]:
        results = await asyncio.gather(*(self.get(p) for p in paths))
        return dict(zip(paths, results))
