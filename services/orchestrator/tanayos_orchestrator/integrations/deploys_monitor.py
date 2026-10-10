"""Remote activity + deploy tracking for one GitHub repo per project (pure logic; the loop lives in deploys.py).

One poll of a repo (all GETs conditional, see deploys_github):
  repo + branches (every 30 min) -> watched branches = default branch + main/staging/production/master that exist
  closed PRs           -> new merges into a watched branch (notify unless you merged it)
  commits per branch   -> new pushes (head moved); notify when an author isn't you
  head status + checks -> CI state of each watched head (re-read only when the head moved or it was pending)
  deployments + their latest status (only for new / unfinished ones) -> deploy timeline; notify on failure, on
                          recovery (success after a failure) and, if enabled, on every finished deploy
The very first poll of a repo records everything silently. Every notification key goes through the `notified`
table, so restarts never repeat one."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Awaitable, Callable

from .deploys_github import GitHubClient
from .deploys_store import FAILED, TERMINAL, DeployStore, iso, parse_ts, utcnow

log = logging.getLogger("tanayos.deploys")

WATCH_NAMES = ("main", "master", "staging", "production")
REPO_INFO_TTL = timedelta(minutes=30)
DEPLOY_WINDOW = timedelta(days=3)      # deployments older than this are ignored
NOTIFY_MAX_AGE = timedelta(hours=6)    # don't notify about deploys that finished long ago (e.g. after downtime)
CHECK_FAIL = {"failure", "error", "timed_out", "action_required", "startup_failure", "cancelled"}
CHECK_PENDING = {"pending", "queued", "in_progress", "waiting", "requested", "expected"}
VERCEL_CONTEXTS = {"vercel"}  # deploy failures are reported by the deploy tracker, not as CI failures

Sender = Callable[..., Any]  # (title, message, *, open_url, group) -> Any
VercelLookup = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]


@dataclass
class Tracked:
    project_id: str
    name: str
    repo: str
    path: str | None = None
    branches: list[str] | None = None  # override
    me_names: set[str] = field(default_factory=set)


def short(sha: str | None) -> str:
    return (sha or "")[:7]


def env_label(environment: str | None, production: bool) -> str:
    if production or (environment or "").lower() == "production":
        return "production"
    env = (environment or "preview").strip()
    return env.lower() if env.lower() in ("preview", "staging") else env


def is_production(d: dict[str, Any]) -> bool:
    return bool(d.get("production_environment")) or (d.get("environment") or "").lower() in ("production", "prod")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


class DeployMonitor:
    def __init__(self, store: DeployStore, client: GitHubClient, *, sender: Sender | None = None,
                 enabled_fn: Callable[[], bool] = lambda: True, web_url: str = "http://127.0.0.1:4100",
                 vercel_lookup: VercelLookup | None = None, now_fn: Callable = utcnow) -> None:
        self.store = store
        self.client = client
        self.sender = sender
        self.enabled_fn = enabled_fn
        self.web_url = web_url.rstrip("/")
        self.vercel_lookup = vercel_lookup
        self.now = now_fn
        self.sent: list[dict[str, Any]] = []  # recent notifications (for tests / debugging)
        self.errors: dict[str, str] = {}     # repo -> last error

    # ------------------------------------------------------------------ notifications
    def _toggle(self, kind: str) -> bool:
        notify = self.store.settings()["notify"]
        if kind in ("push",):
            return notify["pushes_by_others"]
        if kind == "merge":
            return notify["merges"]
        if kind in ("deploy_failed", "deploy_recovered", "checks_failed"):
            return notify["deploy_failures"]
        if kind == "deploy_ok":
            return notify["all_deploys"]
        return True

    def notify(self, kind: str, key: str, t: Tracked, message: str, *, url: str | None = None,
               silent: bool = False) -> bool:
        """Dedupe on `key` (persisted) and deliver when the toggle for `kind` is on. Returns True when sent."""
        if not self.store.mark_notified(key) or silent:
            return False
        if not self._toggle(kind) or not self.enabled_fn():
            return False
        title = f"TanayOS · {t.name}"
        open_url = url or f"{self.web_url}/projects/{t.project_id}"
        self.sent.append({"kind": kind, "key": key, "project_id": t.project_id, "title": title, "message": message,
                          "url": open_url, "ts": iso()})
        del self.sent[:-50]
        if self.sender is not None:
            try:
                self.sender(title, message, open_url=open_url, group=f"tanayos-deploys-{t.project_id}-{kind}")
            except Exception as exc:
                log.warning("deploy notification failed: %r", exc)
        log.info("deploys notified %s: %s", t.project_id, message)
        return True

    # ------------------------------------------------------------------ helpers
    def _is_me(self, t: Tracked, me: str | None, login: str | None, name: str | None) -> bool:
        mine = {n.lower() for n in t.me_names | ({me} if me else set()) if n}
        return bool((login and login.lower() in mine) or (not login and name and name.lower() in mine))

    def _commit_row(self, c: dict[str, Any]) -> dict[str, Any]:
        inner = c.get("commit") or {}
        return {"sha": c.get("sha"), "login": (c.get("author") or {}).get("login"),
                "name": (inner.get("author") or {}).get("name"),
                "message": (inner.get("message") or "").split("\n", 1)[0][:200],
                "date": (inner.get("author") or {}).get("date") or (inner.get("committer") or {}).get("date")}

    async def watched_branches(self, t: Tracked) -> list[str]:
        if t.branches:
            return list(dict.fromkeys(t.branches))
        st = self.store.repo_state(t.repo)
        fresh = st and parse_ts(st.get("updated_at")) and self.now() - parse_ts(st["updated_at"]) < REPO_INFO_TTL \
            and st.get("default_branch")
        if not fresh:
            info = await self.client.repo(t.repo)
            branches = await self.client.branches(t.repo)
            self.store.set_repo_state(t.repo, default_branch=info.get("default_branch") or "main", branches=branches)
            st = self.store.repo_state(t.repo)
        default = st.get("default_branch") or "main"
        names = set(st.get("branches") or [])
        return list(dict.fromkeys([default] + [b for b in WATCH_NAMES if b in names]))

    # ------------------------------------------------------------------ the poll
    async def poll(self, t: Tracked) -> list[dict[str, Any]]:
        """Poll one repo. Returns the notifications sent."""
        before = len(self.sent)
        st = self.store.repo_state(t.repo)
        first = not (st and st.get("initialized"))
        me = await self.client.login()
        watched = await self.watched_branches(t)
        await self._merges(t, watched, me, first)
        for br in watched:
            await self._branch(t, br, me, first)
        await self._deploys(t, me, first)
        self.store.set_repo_state(t.repo, initialized=True)
        self.errors.pop(t.repo, None)
        return self.sent[before:] if len(self.sent) >= before else []

    async def _merges(self, t: Tracked, watched: list[str], me: str | None, first: bool) -> None:
        for p in await self.client.closed_pulls(t.repo):
            base = (p.get("base") or {}).get("ref")
            if not p.get("merged_at") or base not in watched:
                continue
            m = {"number": p.get("number"), "title": (p.get("title") or "")[:200],
                 "author": (p.get("user") or {}).get("login"), "base": base, "merged_at": p.get("merged_at"),
                 "url": p.get("html_url"), "merge_sha": p.get("merge_commit_sha")}
            if not self.store.upsert_merge(t.repo, m):
                continue
            merged_at = parse_ts(m["merged_at"])
            if first or not merged_at or self.now() - merged_at > timedelta(hours=24):
                self.store.mark_notified(f"merge:{t.repo}:{m['number']}")
                continue
            merged_by = None
            try:
                merged_by = ((await self.client.pull(t.repo, m["number"])).get("merged_by") or {}).get("login")
                self.store.set_merged_by(t.repo, m["number"], merged_by)
            except Exception as exc:
                log.debug("could not read PR #%s: %r", m["number"], exc)
            if self._is_me(t, me, merged_by or m["author"], None):
                self.store.mark_notified(f"merge:{t.repo}:{m['number']}")
                continue
            who = merged_by or m["author"] or "someone"
            by = f" (by {m['author']})" if m["author"] and m["author"] != who else ""
            self.notify("merge", f"merge:{t.repo}:{m['number']}", t,
                        f"{t.name}: {who} merged PR #{m['number']} “{m['title'][:80]}”{by} into {base}", url=m["url"])

    async def _branch(self, t: Tracked, branch: str, me: str | None, first: bool) -> None:
        commits = await self.client.commits(t.repo, branch)
        if not commits:
            return
        rows = [self._commit_row(c) for c in commits]
        for r in rows:
            if r["sha"]:
                self.store.put_commit(t.repo, r["sha"], branch=branch, login=r["login"], name=r["name"],
                                      message=r["message"], date=r["date"])
        head = rows[0]["sha"]
        prev = self.store.head(t.repo, branch)
        if prev != head:
            if prev is not None:
                new: list[dict[str, Any]] = []
                for r in rows:
                    if r["sha"] == prev:
                        break
                    new.append(r)
                more = len(new) == len(rows)  # prev not in the page: force-push or > page size
                pcommits = [{"sha": r["sha"], "author": r["login"] or r["name"] or "?", "message": r["message"],
                             "date": r["date"], "mine": self._is_me(t, me, r["login"], r["name"])} for r in new]
                by_others = any(not c["mine"] for c in pcommits)
                merge = self.store.merge_for_sha(t.repo, head)
                self.store.add_push(t.repo, branch, prev, head, pcommits, more=more, by_others=by_others,
                                    merge_pr=merge["number"] if merge else None)
                others = sorted({c["author"] for c in pcommits if not c["mine"]})
                covered = merge is not None and self.store.settings()["notify"]["merges"]
                if by_others and not first and not covered:
                    n = len(pcommits)
                    who = others[0] if len(others) == 1 else f"{others[0]} +{len(others) - 1}"
                    count = f"{n}+ commits" if more else _plural(n, "commit")
                    msg = f"{t.name}: {who} pushed {count} to {branch}"
                    if pcommits:
                        msg += f" — “{pcommits[0]['message'][:70]}”"
                    self.notify("push", f"push:{t.repo}:{branch}:{head}", t, msg,
                                url=f"https://github.com/{t.repo}/commits/{branch}")
            self.store.set_head(t.repo, branch, head)
        await self._head_checks(t, branch, head, rows[0], me, first)

    async def _head_checks(self, t: Tracked, branch: str, sha: str, head_row: dict[str, Any], me: str | None,
                           first: bool) -> None:
        prev = self.store.head_check(t.repo, branch)
        if prev and prev["sha"] == sha and prev["state"] not in (None, "pending"):
            return
        summary: list[dict[str, Any]] = []
        try:
            combined = await self.client.combined_status(t.repo, sha)
            for s in combined.get("statuses") or []:
                summary.append({"name": s.get("context"), "state": s.get("state"), "url": s.get("target_url"),
                                "kind": "status", "description": (s.get("description") or "")[:140]})
            for r in await self.client.check_runs(t.repo, sha):
                state = r.get("conclusion") or r.get("status")
                summary.append({"name": r.get("name"), "state": state, "url": r.get("html_url"), "kind": "check",
                                "app": (r.get("app") or {}).get("slug")})
        except Exception as exc:
            log.debug("checks for %s@%s failed: %r", t.repo, branch, exc)
            return
        states = [s["state"] for s in summary]
        overall = None
        if any(s in CHECK_FAIL for s in states):
            overall = "failure"
        elif any(s in CHECK_PENDING for s in states):
            overall = "pending"
        elif states:
            overall = "success"
        self.store.set_head_check(t.repo, branch, sha, overall, summary)
        failing = [s for s in summary if s["state"] in CHECK_FAIL and (s["name"] or "").lower() not in VERCEL_CONTEXTS
                   and (s.get("app") or "") != "vercel"]
        if failing:
            who = head_row.get("login") or head_row.get("name") or "someone"
            who = "you" if self._is_me(t, me, head_row.get("login"), head_row.get("name")) else who
            names = ", ".join(sorted({s["name"] or "?" for s in failing}))[:120]
            self.notify("checks_failed", f"checks:{t.repo}:{sha}", t,
                        f"{t.name}: checks failed on {branch} ({short(sha)} by {who}): {names}",
                        url=failing[0].get("url"), silent=first)

    async def _deploys(self, t: Tracked, me: str | None, first: bool) -> None:
        cutoff = self.now() - DEPLOY_WINDOW
        items = [d for d in await self.client.deployments(t.repo)
                 if (parse_ts(d.get("created_at")) or self.now()) >= cutoff]
        items.sort(key=lambda d: (d.get("created_at") or "", d.get("id") or 0))  # oldest first: "previous" is right
        for d in items:
            await self._deploy(t, d, me, first)

    async def _author(self, t: Tracked, sha: str | None) -> dict[str, Any] | None:
        if not sha:
            return None
        row = self.store.commit(t.repo, sha)
        if row:
            return row
        try:
            c = await self.client.commit(t.repo, sha)
        except Exception:
            return None
        r = self._commit_row(c or {})
        self.store.put_commit(t.repo, sha, branch=None, login=r["login"], name=r["name"], message=r["message"],
                              date=r["date"])
        return self.store.commit(t.repo, sha)

    async def _deploy(self, t: Tracked, d: dict[str, Any], me: str | None, first: bool) -> None:
        did = d.get("id")
        if did is None:
            return
        existing = self.store.deploy(t.repo, did)
        if existing and existing.get("state") in TERMINAL:
            return
        statuses = await self.client.deployment_statuses(t.repo, did)
        latest = statuses[0] if statuses else {}
        state = latest.get("state") or "pending"
        if state == "inactive" and existing and existing.get("state") in ("success", "failure", "error"):
            return
        sha = d.get("sha")
        commit = await self._author(t, sha)
        production = is_production(d)
        environment = d.get("environment") or latest.get("environment") or "Preview"
        author_login = (commit or {}).get("login")
        author = author_login or (commit or {}).get("name") or (d.get("creator") or {}).get("login")
        row = {
            "id": did, "environment": environment, "production": int(production), "sha": sha,
            "branch": self._default_branch(t) if production else (commit or {}).get("branch"),
            "creator": (d.get("creator") or {}).get("login"), "author": author, "state": state,
            "url": latest.get("environment_url") or latest.get("target_url"),
            "log_url": latest.get("log_url") or latest.get("target_url"),
            "description": (latest.get("description") or d.get("description") or "")[:200] or None,
            "created_at": d.get("created_at"),
            "finished_at": latest.get("created_at") if state in TERMINAL else None,
        }
        prev_state = existing.get("state") if existing else None
        if state in FAILED and self.vercel_lookup is not None:
            try:
                extra = await self.vercel_lookup(row)
                if extra:
                    row["error"] = (extra.get("error") or None)
                    row["branch"] = extra.get("branch") or row["branch"]
                    row["author"] = row["author"] or extra.get("author")
            except Exception as exc:
                log.debug("vercel lookup failed: %r", exc)
        self.store.upsert_deploy(t.repo, row)
        if state == prev_state or state not in TERMINAL or state == "inactive":
            return
        finished = parse_ts(row["finished_at"]) or self.now()
        silent = first or self.now() - finished > NOTIFY_MAX_AGE
        label = env_label(environment, production)
        mine = self._is_me(t, me, author_login, (commit or {}).get("name"))
        who = "your push" if mine else f"{author}'s push" if author else "a push"
        where = f" to {row['branch']}" if row["branch"] and not production else ""
        if state in FAILED:
            err = f": {row['error'][:120]}" if row.get("error") else ""
            self.notify("deploy_failed", f"deploy:{t.repo}:{did}:failed", t,
                        f"{t.name} {label} deploy FAILED — triggered by {who}{where} ({short(sha)}){err}",
                        url=row["log_url"] or row["url"], silent=silent)
            return
        prev = self.store.previous_terminal(t.repo, environment, row["created_at"] or iso(), did,
                                            None if production else row["branch"])
        if prev and prev.get("state") in FAILED:
            self.notify("deploy_recovered", f"deploy:{t.repo}:{did}:recovered", t,
                        f"{t.name} {label} deploy recovered — {short(sha)} by {'you' if mine else author or '?'} is live",
                        url=row["url"], silent=silent)
        else:
            self.notify("deploy_ok", f"deploy:{t.repo}:{did}:ok", t,
                        f"{t.name} {label} deploy ready{where} — {short(sha)} by {'you' if mine else author or '?'}",
                        url=row["url"], silent=silent)

    def _default_branch(self, t: Tracked) -> str:
        st = self.store.repo_state(t.repo) or {}
        return st.get("default_branch") or "main"

    def inflight(self, repo: str) -> bool:
        return bool(self.store.open_deploys(repo, iso(self.now() - timedelta(hours=2))))


__all__ = ["DeployMonitor", "Tracked", "env_label", "short", "is_production"]
