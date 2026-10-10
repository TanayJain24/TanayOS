"""Local git awareness for the deploys integration: branch, upstream ahead/behind (as of the last fetch), uncommitted
changes, unpushed commits, and per-branch tracking ("behind by 3 on staging"). Read-only except `git fetch`, which
only updates remote-tracking refs (never the working tree, never a branch)."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .deploys_store import iso

SEP = "\x1f"
WATCH_LOCAL = ("main", "master", "staging", "production")
_TRACK = re.compile(r"(ahead|behind) (\d+)")


def _git(path: Path, *args: str, timeout: float = 8.0, env: dict[str, str] | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", *args], cwd=str(path), capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", **(env or {})})
        return p.returncode, p.stdout.strip() if p.returncode == 0 else (p.stderr or p.stdout).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, repr(exc)


def is_repo(path_str: str) -> bool:
    path = Path(path_str).expanduser()
    if not path.is_dir():
        return False
    rc, out = _git(path, "rev-parse", "--is-inside-work-tree")
    return rc == 0 and out == "true"


def origin_url(path_str: str) -> str | None:
    rc, out = _git(Path(path_str).expanduser(), "remote", "get-url", "origin")
    if rc != 0:  # git 2.15 has get-url, but fall back to config just in case
        rc, out = _git(Path(path_str).expanduser(), "config", "--get", "remote.origin.url")
    return out if rc == 0 and out else None


def fetch(path_str: str, timeout: float = 45.0) -> tuple[bool, str]:
    """`git fetch --quiet --no-tags origin` (remote-tracking refs only). Never prompts for credentials."""
    path = Path(path_str).expanduser()
    rc, out = _git(path, "-c", "gc.auto=0", "fetch", "--quiet", "--no-tags", "origin", timeout=timeout,
                   env={"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=10"})
    return rc == 0, "" if rc == 0 else out[-300:]


def _commits(path: Path, rev_args: list[str], limit: int = 20) -> list[dict[str, str]]:
    rc, out = _git(path, "log", f"-n{limit}", f"--format=%h{SEP}%an{SEP}%s{SEP}%cI", *rev_args)
    if rc != 0 or not out:
        return []
    res = []
    for ln in out.splitlines():
        parts = ln.split(SEP)
        if len(parts) == 4:
            res.append({"sha": parts[0], "author": parts[1], "subject": parts[2][:160], "date": parts[3]})
    return res


def _count(path: Path, rng: str) -> int:
    rc, out = _git(path, "rev-list", "--count", rng)
    try:
        return int(out) if rc == 0 else 0
    except ValueError:
        return 0


def compute(path_str: str, *, last_fetch_at: str | None = None, fetch_error: str | None = None) -> dict[str, Any]:
    path = Path(path_str).expanduser()
    base: dict[str, Any] = {"is_repo": False, "computed_at": iso(), "last_fetch_at": last_fetch_at,
                            "fetch_error": fetch_error}
    if not is_repo(path_str):
        return base
    rc, branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD")
    if rc != 0 or not branch:
        rc, branch = _git(path, "symbolic-ref", "--short", "HEAD")
    branch = branch if rc == 0 and branch and branch != "HEAD" else None

    rc, porcelain = _git(path, "status", "--porcelain")
    lines = [ln for ln in porcelain.splitlines() if ln.strip()] if rc == 0 else []
    untracked = sum(1 for ln in lines if ln.startswith("??"))

    rc, upstream = _git(path, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    upstream = upstream if rc == 0 and upstream and "@{u}" not in upstream else None

    ahead = behind = 0
    if upstream:
        ahead, behind = _count(path, f"{upstream}..HEAD"), _count(path, f"HEAD..{upstream}")
        unpushed = _commits(path, [f"{upstream}..HEAD"])
    else:
        unpushed = _commits(path, ["HEAD", "--not", "--remotes"])
        ahead = len(unpushed)

    # every local branch with an upstream: "[ahead 1, behind 2]" / "[gone]"
    branches: list[dict[str, Any]] = []
    rc, out = _git(path, "for-each-ref", f"--format=%(refname:short){SEP}%(upstream:short){SEP}%(upstream:track)",
                   "refs/heads")
    if rc == 0:
        for ln in out.splitlines():
            parts = ln.split(SEP)
            if len(parts) != 3:
                continue
            name, up, track = parts
            counts = {k: int(v) for k, v in _TRACK.findall(track)}
            entry = {"name": name, "upstream": up or None, "ahead": counts.get("ahead", 0),
                     "behind": counts.get("behind", 0), "gone": "gone" in track, "current": name == branch}
            # stale feature branches being "behind" is noise; unpushed work on any branch is not
            if name == branch or name in WATCH_LOCAL or entry["ahead"]:
                branches.append(entry)
    branches.sort(key=lambda b: (not b["current"], b["name"]))

    summary: list[str] = []
    if lines:
        summary.append(f"{len(lines)} uncommitted change{'s' if len(lines) != 1 else ''}")
    other_unpushed = [b for b in branches if b["ahead"] and not b["current"] and b["name"] not in WATCH_LOCAL]
    for b in branches:
        if b in other_unpushed[3:]:
            continue
        bits = []
        if b["ahead"]:
            bits.append(f"{b['ahead']} unpushed commit{'s' if b['ahead'] != 1 else ''}")
        if b["behind"]:
            bits.append(f"behind {b['upstream'] or 'origin'} by {b['behind']}")
        if bits:
            summary.append(f"{' · '.join(bits)} on {b['name']}")
    if len(other_unpushed) > 3:
        summary.append(f"+{len(other_unpushed) - 3} more branches with unpushed commits")
    if not upstream and branch and unpushed:
        summary.append(f"{len(unpushed)} commit{'s' if len(unpushed) != 1 else ''} on {branch} not on any remote")

    return {
        **base, "is_repo": True, "branch": branch, "upstream": upstream, "ahead": ahead, "behind": behind,
        "changed_files": len(lines), "untracked": untracked, "unpushed": unpushed, "branches": branches,
        "summary": summary, "has_origin": origin_url(path_str) is not None,
    }


__all__ = ["compute", "fetch", "is_repo", "origin_url"]
