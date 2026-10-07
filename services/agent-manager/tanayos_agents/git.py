"""Git helpers. Written for old git (2.15): no `branch --show-current`, no `worktree remove`."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

WT_DIR_SUFFIX = "-tanayos-wt"
BRANCH_PREFIX = "tanayos/"


class GitError(RuntimeError):
    pass


def run_git(args: list[str], cwd: str | Path, git_bin: str = "git", check: bool = True,
            timeout: float = 60) -> subprocess.CompletedProcess:
    p = subprocess.run([git_bin, *args], cwd=str(cwd), capture_output=True, text=True,
                       timeout=timeout)
    if check and p.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed ({p.returncode}): {p.stderr.strip()}")
    return p


def repo_root(path: str | Path, git_bin: str = "git") -> Path | None:
    p = Path(path)
    if not p.is_dir():
        return None
    r = run_git(["rev-parse", "--show-toplevel"], p, git_bin, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return Path(r.stdout.strip()).resolve()


def current_branch(path: str | Path, git_bin: str = "git") -> str | None:
    r = run_git(["rev-parse", "--abbrev-ref", "HEAD"], path, git_bin, check=False)
    return r.stdout.strip() or None if r.returncode == 0 else None


def head_sha(path: str | Path, git_bin: str = "git") -> str | None:
    r = run_git(["rev-parse", "--verify", "HEAD"], path, git_bin, check=False)
    return r.stdout.strip() or None if r.returncode == 0 else None


def worktree_location(root: Path, short_id: str) -> Path:
    """`<parent-of-repo>/<repo-name>-tanayos-wt/<short-id>` — outside the repo."""
    return root.parent / f"{root.name}{WT_DIR_SUFFIX}" / short_id


@dataclass
class Worktree:
    path: Path
    branch: str
    base_sha: str
    base_branch: str | None
    repo_root: Path


def list_worktrees(root: Path, git_bin: str = "git") -> list[dict]:
    r = run_git(["worktree", "list", "--porcelain"], root, git_bin)
    out, cur = [], {}
    for line in r.stdout.splitlines():
        if not line.strip():
            if cur:
                out.append(cur)
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v or True
    if cur:
        out.append(cur)
    return out


def create_worktree(root: Path, short_id: str, slug: str, git_bin: str = "git") -> Worktree:
    base_sha = head_sha(root, git_bin)
    if not base_sha:
        raise GitError(f"{root} has no commits; cannot create a worktree")
    base_branch = current_branch(root, git_bin)
    branch = f"{BRANCH_PREFIX}{short_id}-{slug}"
    path = worktree_location(root, short_id)
    if path.exists():
        raise GitError(f"worktree path already exists: {path}")
    for wt in list_worktrees(root, git_bin):
        if wt.get("branch") == f"refs/heads/{branch}":
            raise GitError(f"branch {branch} is already checked out at {wt.get('worktree')}")
    path.parent.mkdir(parents=True, exist_ok=True)
    run_git(["worktree", "add", "-b", branch, str(path), base_sha], root, git_bin, timeout=300)
    return Worktree(path=path.resolve(), branch=branch, base_sha=base_sha,
                    base_branch=base_branch, repo_root=root)


def is_tanayos_worktree(root: Path, path: Path, branch: str | None) -> bool:
    """Only paths we would have created: <parent>/<repo>-tanayos-wt/<id> on a tanayos/ branch."""
    try:
        expected_parent = (root.parent / f"{root.name}{WT_DIR_SUFFIX}").resolve()
        return (path.resolve().parent == expected_parent
                and bool(branch) and branch.startswith(BRANCH_PREFIX))
    except OSError:
        return False


def worktree_dirty(path: Path, git_bin: str = "git") -> bool:
    r = run_git(["status", "--porcelain"], path, git_bin, check=False)
    return bool(r.stdout.strip())


def remove_worktree(root: Path, path: Path, git_bin: str = "git",
                    delete_branch: str | None = None) -> None:
    """git 2.15 has no `worktree remove`: delete the directory, then `worktree prune`."""
    if path.exists():
        shutil.rmtree(path)
    run_git(["worktree", "prune"], root, git_bin)
    if delete_branch:
        run_git(["branch", "-D", delete_branch], root, git_bin, check=False)
    parent = path.parent
    try:
        if parent.name.endswith(WT_DIR_SUFFIX) and not any(parent.iterdir()):
            parent.rmdir()
    except OSError:
        pass


def diff_against(path: Path, base_sha: str | None, git_bin: str = "git") -> str:
    """Tracked changes (committed on the agent branch + uncommitted) vs the base, plus untracked."""
    args = ["diff", base_sha] if base_sha else ["diff", "HEAD"]
    d = run_git([*args, "--"], path, git_bin, check=False).stdout
    u = run_git(["ls-files", "--others", "--exclude-standard"], path, git_bin, check=False).stdout
    untracked = [f for f in u.splitlines() if f.strip()]
    parts = [d.rstrip("\n")] if d.strip() else []
    if untracked:
        parts.append("# Untracked files:\n" + "\n".join(f"#   {f}" for f in untracked))
    return "\n\n".join(parts) + ("\n" if parts else "")
