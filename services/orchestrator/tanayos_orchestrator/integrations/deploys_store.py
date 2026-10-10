"""SQLite store for the deploys integration (data/deploys.sqlite): settings, ETag cache, branch heads, pushes,
PR merges, deployments, head checks, local git snapshots and the notification dedupe table (survives restarts)."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS: dict[str, Any] = {
    "notify": {
        "pushes_by_others": True,  # someone else pushed to main / staging / the default branch
        "merges": True,            # a PR (not merged by you) landed in main / staging
        "deploy_failures": True,   # a deploy (or the checks on a watched branch head) failed, and recoveries
        "all_deploys": False,      # every finished deploy, success included
    },
    "repos": {},       # project id -> "owner/repo" override ("" = don't track)
    "branches": {},    # project id -> [branch, ...] override of the watched branches
    "vercel_team": "",  # optional Vercel team slug / id for the richer Vercel API lookups
}

TERMINAL = {"success", "failure", "error", "inactive"}
FAILED = {"failure", "error"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS etags (url TEXT PRIMARY KEY, etag TEXT NOT NULL, body TEXT NOT NULL, ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notified (key TEXT PRIMARY KEY, ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS repo_state (
  repo TEXT PRIMARY KEY, default_branch TEXT, branches TEXT NOT NULL DEFAULT '[]', initialized INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS branch_heads (repo TEXT NOT NULL, branch TEXT NOT NULL, sha TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY (repo, branch));
CREATE TABLE IF NOT EXISTS commits (repo TEXT NOT NULL, sha TEXT NOT NULL, branch TEXT, login TEXT, name TEXT, message TEXT,
  date TEXT, PRIMARY KEY (repo, sha));
CREATE TABLE IF NOT EXISTS pushes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, branch TEXT NOT NULL, before_sha TEXT, head_sha TEXT NOT NULL,
  count INTEGER NOT NULL, more INTEGER NOT NULL DEFAULT 0, authors TEXT NOT NULL, by_others INTEGER NOT NULL,
  commits TEXT NOT NULL, merge_pr INTEGER, detected_at TEXT NOT NULL, UNIQUE (repo, branch, head_sha)
);
CREATE TABLE IF NOT EXISTS merges (
  repo TEXT NOT NULL, number INTEGER NOT NULL, title TEXT, author TEXT, merged_by TEXT, base TEXT, merged_at TEXT,
  url TEXT, merge_sha TEXT, PRIMARY KEY (repo, number)
);
CREATE TABLE IF NOT EXISTS deploys (
  repo TEXT NOT NULL, id INTEGER NOT NULL, environment TEXT, production INTEGER NOT NULL DEFAULT 0, sha TEXT, branch TEXT,
  creator TEXT, author TEXT, state TEXT, url TEXT, log_url TEXT, description TEXT, error TEXT, created_at TEXT,
  finished_at TEXT, updated_at TEXT, PRIMARY KEY (repo, id)
);
CREATE INDEX IF NOT EXISTS deploys_created ON deploys (repo, created_at);
CREATE TABLE IF NOT EXISTS head_checks (repo TEXT NOT NULL, branch TEXT NOT NULL, sha TEXT NOT NULL, state TEXT,
  summary TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL, PRIMARY KEY (repo, branch));
CREATE TABLE IF NOT EXISTS git_snapshots (project_id TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT NOT NULL);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _merge_settings(raw: Any) -> dict[str, Any]:
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    if not isinstance(raw, dict):
        return out
    notify = raw.get("notify")
    if isinstance(notify, dict):
        for k, v in notify.items():
            if k in out["notify"] and isinstance(v, bool):
                out["notify"][k] = v
    for key in ("repos", "branches"):
        v = raw.get(key)
        if isinstance(v, dict):
            out[key] = dict(v)
    if isinstance(raw.get("vercel_team"), str):
        out["vercel_team"] = raw["vercel_team"]
    return out


class DeployStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, args)

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    # ------------------------------------------------------------------ kv / settings
    def kv_get(self, key: str, default: Any = None) -> Any:
        r = self._one("SELECT value FROM kv WHERE key=?", (key,))
        if not r:
            return default
        try:
            return json.loads(r["value"])
        except ValueError:
            return default

    def kv_set(self, key: str, value: Any) -> None:
        self._x("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)))

    def settings(self) -> dict[str, Any]:
        return _merge_settings(self.kv_get("settings"))

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.settings()
        if isinstance(patch.get("notify"), dict):
            unknown = sorted(set(patch["notify"]) - set(DEFAULT_SETTINGS["notify"]))
            if unknown:
                raise ValueError(f"unknown notify toggle(s): {', '.join(unknown)}")
            for k, v in patch["notify"].items():
                cur["notify"][k] = bool(v)
        if isinstance(patch.get("repos"), dict):
            for pid, repo in patch["repos"].items():
                if repo is None:
                    cur["repos"].pop(pid, None)
                else:
                    cur["repos"][pid] = str(repo).strip()
        if isinstance(patch.get("branches"), dict):
            for pid, br in patch["branches"].items():
                if not br:
                    cur["branches"].pop(pid, None)
                else:
                    cur["branches"][pid] = [str(b).strip() for b in br if str(b).strip()]
        if isinstance(patch.get("vercel_team"), str):
            cur["vercel_team"] = patch["vercel_team"].strip()
        self.kv_set("settings", cur)
        return cur

    # ------------------------------------------------------------------ etags
    def etag_get(self, url: str) -> tuple[str, Any] | None:
        r = self._one("SELECT etag, body FROM etags WHERE url=?", (url,))
        if not r:
            return None
        try:
            return r["etag"], json.loads(r["body"])
        except ValueError:
            return None

    def etag_set(self, url: str, etag: str, body: Any) -> None:
        self._x("INSERT INTO etags(url, etag, body, ts) VALUES(?,?,?,?) ON CONFLICT(url) DO UPDATE SET "
                "etag=excluded.etag, body=excluded.body, ts=excluded.ts", (url, etag, json.dumps(body), iso()))

    # ------------------------------------------------------------------ notification dedupe
    def was_notified(self, key: str) -> bool:
        return self._one("SELECT 1 AS x FROM notified WHERE key=?", (key,)) is not None

    def mark_notified(self, key: str) -> bool:
        """True when the key is new (so the caller should notify)."""
        cur = self._x("INSERT OR IGNORE INTO notified(key, ts) VALUES(?, ?)", (key, iso()))
        return cur.rowcount > 0

    # ------------------------------------------------------------------ repo state
    def repo_state(self, repo: str) -> dict[str, Any] | None:
        r = self._one("SELECT * FROM repo_state WHERE repo=?", (repo,))
        if r:
            r["branches"] = json.loads(r["branches"] or "[]")
        return r

    def set_repo_state(self, repo: str, *, default_branch: str | None = None, branches: list[str] | None = None,
                       initialized: bool | None = None) -> None:
        cur = self.repo_state(repo) or {"default_branch": None, "branches": [], "initialized": 0}
        self._x("INSERT INTO repo_state(repo, default_branch, branches, initialized, updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(repo) DO UPDATE SET default_branch=excluded.default_branch, branches=excluded.branches, "
                "initialized=excluded.initialized, updated_at=excluded.updated_at",
                (repo, default_branch if default_branch is not None else cur["default_branch"],
                 json.dumps(branches if branches is not None else cur["branches"]),
                 int(initialized if initialized is not None else bool(cur["initialized"])), iso()))

    def head(self, repo: str, branch: str) -> str | None:
        r = self._one("SELECT sha FROM branch_heads WHERE repo=? AND branch=?", (repo, branch))
        return r["sha"] if r else None

    def set_head(self, repo: str, branch: str, sha: str) -> None:
        self._x("INSERT INTO branch_heads(repo, branch, sha, updated_at) VALUES(?,?,?,?) ON CONFLICT(repo, branch) "
                "DO UPDATE SET sha=excluded.sha, updated_at=excluded.updated_at", (repo, branch, sha, iso()))

    def heads(self, repo: str) -> dict[str, str]:
        return {r["branch"]: r["sha"] for r in self._all("SELECT branch, sha FROM branch_heads WHERE repo=?", (repo,))}

    # ------------------------------------------------------------------ commits (sha -> author/branch cache)
    def put_commit(self, repo: str, sha: str, *, branch: str | None, login: str | None, name: str | None,
                   message: str | None, date: str | None) -> None:
        self._x("INSERT INTO commits(repo, sha, branch, login, name, message, date) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(repo, sha) DO UPDATE SET branch=COALESCE(commits.branch, excluded.branch), "
                "login=COALESCE(excluded.login, commits.login), name=COALESCE(excluded.name, commits.name), "
                "message=COALESCE(excluded.message, commits.message), date=COALESCE(excluded.date, commits.date)",
                (repo, sha, branch, login, name, message, date))

    def commit(self, repo: str, sha: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM commits WHERE repo=? AND sha=?", (repo, sha))

    # ------------------------------------------------------------------ pushes / merges
    def add_push(self, repo: str, branch: str, before: str | None, head: str, commits: list[dict], *, more: bool,
                 by_others: bool, merge_pr: int | None = None) -> int | None:
        authors = sorted({c.get("author") or "?" for c in commits})
        cur = self._x("INSERT OR IGNORE INTO pushes(repo, branch, before_sha, head_sha, count, more, authors, by_others, "
                      "commits, merge_pr, detected_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (repo, branch, before, head, len(commits), int(more), json.dumps(authors), int(by_others),
                       json.dumps(commits[:30]), merge_pr, iso()))
        return cur.lastrowid if cur.rowcount else None

    def pushes(self, repos: list[str] | None = None, *, limit: int = 30, since: str | None = None,
               others_only: bool = False) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM pushes WHERE 1=1", []
        if repos is not None:
            if not repos:
                return []
            sql += f" AND repo IN ({','.join('?' * len(repos))})"
            args += repos
        if since:
            sql += " AND detected_at >= ?"
            args.append(since)
        if others_only:
            sql += " AND by_others=1"
        sql += " ORDER BY detected_at DESC, id DESC LIMIT ?"
        args.append(limit)
        out = self._all(sql, tuple(args))
        for r in out:
            r["authors"] = json.loads(r["authors"])
            r["commits"] = json.loads(r["commits"])
            r["by_others"] = bool(r["by_others"])
            r["more"] = bool(r["more"])
        return out

    def upsert_merge(self, repo: str, m: dict[str, Any]) -> bool:
        cur = self._x("INSERT OR IGNORE INTO merges(repo, number, title, author, merged_by, base, merged_at, url, merge_sha) "
                      "VALUES(?,?,?,?,?,?,?,?,?)", (repo, m["number"], m.get("title"), m.get("author"), m.get("merged_by"),
                                                     m.get("base"), m.get("merged_at"), m.get("url"), m.get("merge_sha")))
        return cur.rowcount > 0

    def set_merged_by(self, repo: str, number: int, merged_by: str | None) -> None:
        self._x("UPDATE merges SET merged_by=? WHERE repo=? AND number=?", (merged_by, repo, number))

    def merge_for_sha(self, repo: str, sha: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM merges WHERE repo=? AND merge_sha=?", (repo, sha))

    def merges(self, repos: list[str], *, limit: int = 20, since: str | None = None) -> list[dict[str, Any]]:
        if not repos:
            return []
        sql = f"SELECT * FROM merges WHERE repo IN ({','.join('?' * len(repos))})"
        args: list[Any] = list(repos)
        if since:
            sql += " AND merged_at >= ?"
            args.append(since)
        sql += " ORDER BY merged_at DESC LIMIT ?"
        args.append(limit)
        return self._all(sql, tuple(args))

    # ------------------------------------------------------------------ deploys
    def deploy(self, repo: str, deploy_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM deploys WHERE repo=? AND id=?", (repo, deploy_id))

    def upsert_deploy(self, repo: str, d: dict[str, Any]) -> None:
        cols = ["environment", "production", "sha", "branch", "creator", "author", "state", "url", "log_url",
                "description", "error", "created_at", "finished_at"]
        prev = self.deploy(repo, d["id"]) or {}
        vals = [d.get(c, prev.get(c)) if d.get(c) is not None else prev.get(c) for c in cols]
        self._x(f"INSERT INTO deploys(repo, id, {', '.join(cols)}, updated_at) VALUES(?, ?, {', '.join('?' * len(cols))}, ?) "
                f"ON CONFLICT(repo, id) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in cols)}, "
                "updated_at=excluded.updated_at", (repo, d["id"], *vals, iso()))

    def deploys(self, repos: list[str], *, limit: int = 30, since: str | None = None,
                environment: str | None = None) -> list[dict[str, Any]]:
        if not repos:
            return []
        sql = f"SELECT * FROM deploys WHERE repo IN ({','.join('?' * len(repos))})"
        args: list[Any] = list(repos)
        if since:
            sql += " AND created_at >= ?"
            args.append(since)
        if environment:
            sql += " AND lower(environment)=lower(?)"
            args.append(environment)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        args.append(limit)
        out = self._all(sql, tuple(args))
        for r in out:
            r["production"] = bool(r["production"])
        return out

    def open_deploys(self, repo: str, since: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM deploys WHERE repo=? AND created_at >= ? AND (state IS NULL OR state NOT IN "
                         "('success','failure','error','inactive'))", (repo, since))

    def previous_terminal(self, repo: str, environment: str, before_created: str, deploy_id: int,
                          branch: str | None = None) -> dict[str, Any] | None:
        sql = ("SELECT * FROM deploys WHERE repo=? AND lower(environment)=lower(?) AND id != ? AND created_at <= ? "
               "AND state IN ('success','failure','error')")
        args: list[Any] = [repo, environment, deploy_id, before_created]
        if branch:
            sql += " AND branch=?"
            args.append(branch)
        return self._one(sql + " ORDER BY created_at DESC, id DESC LIMIT 1", tuple(args))

    def latest_terminal(self, repo: str, *, production: bool = True) -> dict[str, Any] | None:
        env_clause = "(production=1 OR lower(environment)='production')" if production else "1=1"
        return self._one(f"SELECT * FROM deploys WHERE repo=? AND {env_clause} AND state IN ('success','failure','error') "
                         "ORDER BY created_at DESC, id DESC LIMIT 1", (repo,))

    # ------------------------------------------------------------------ head checks
    def head_check(self, repo: str, branch: str) -> dict[str, Any] | None:
        r = self._one("SELECT * FROM head_checks WHERE repo=? AND branch=?", (repo, branch))
        if r:
            r["summary"] = json.loads(r["summary"])
        return r

    def set_head_check(self, repo: str, branch: str, sha: str, state: str | None, summary: list[dict]) -> None:
        self._x("INSERT INTO head_checks(repo, branch, sha, state, summary, updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(repo, branch) DO UPDATE SET sha=excluded.sha, state=excluded.state, summary=excluded.summary, "
                "updated_at=excluded.updated_at", (repo, branch, sha, state, json.dumps(summary), iso()))

    def head_checks(self, repo: str) -> list[dict[str, Any]]:
        out = self._all("SELECT * FROM head_checks WHERE repo=? ORDER BY branch", (repo,))
        for r in out:
            r["summary"] = json.loads(r["summary"])
        return out

    # ------------------------------------------------------------------ local git snapshots
    def set_git(self, project_id: str, data: dict[str, Any]) -> None:
        self._x("INSERT INTO git_snapshots(project_id, data, updated_at) VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE "
                "SET data=excluded.data, updated_at=excluded.updated_at", (project_id, json.dumps(data), iso()))

    def git(self, project_id: str) -> dict[str, Any] | None:
        r = self._one("SELECT data FROM git_snapshots WHERE project_id=?", (project_id,))
        return json.loads(r["data"]) if r else None

    def all_git(self) -> dict[str, dict[str, Any]]:
        return {r["project_id"]: json.loads(r["data"]) for r in self._all("SELECT project_id, data FROM git_snapshots")}


__all__ = ["DeployStore", "DEFAULT_SETTINGS", "TERMINAL", "FAILED", "iso", "utcnow", "parse_ts"]
