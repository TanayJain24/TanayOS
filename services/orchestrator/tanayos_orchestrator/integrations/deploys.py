"""deploys integration: local git awareness + GitHub pushes / PR merges / deploys (Vercel via GitHub Deployments).

Plug-in contract (integrations/__init__.py): router, start, briefing, context, doctor, handle_chat, plus
`project_alerts(project_id) -> list[dict]` for the attention system.

Loops (start):
- every GIT_INTERVAL_S (120 s) per non-archived git project: branch, ahead/behind, uncommitted, unpushed commits;
  `git fetch --no-tags origin` at most every FETCH_INTERVAL_S (600 s), never while a ship run is busy in that folder.
- every ~150 s per tracked GitHub repo (60 s while a deploy is building, 600 s when the rate limit runs low):
  DeployMonitor.poll (conditional requests; 304s are free).
Data: data/deploys.sqlite (DeployStore). GitHub token: `gh auth token` at runtime. Optional Vercel token: Keychain
(service "TanayOS", account "vercel") via secrets_store.

REST (prefix /api/integrations/deploys):
  GET  /status                 trackers, gh/rate-limit state, settings, vercel token present
  GET  /git                    {projects: {id: GitSnapshot}, updated_at}     (?refresh=1 recomputes, no fetch)
  GET  /projects/{id}          {repo, git, deploys, pushes, merges, checks, alerts, ...}
  GET  /deploys                ?project_id&limit&environment
  GET  /pushes                 ?project_id&others=1&limit
  GET  /alerts                 {project_id: [alert]}
  GET  /settings  PUT /settings {notify?, repos?, branches?, vercel_team?}
  PUT  /vercel-token {token}   DELETE /vercel-token
  POST /refresh                {fetch?: bool} poll now (throttled to once per 20 s)
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Body, HTTPException, Request

from tanayos_core.models import ChatMessage

from . import deploys_git
from .deploys_github import GitHubClient, GitHubError, NotAuthed, RateLimited, find_gh, parse_repo
from .deploys_monitor import DeployMonitor, Tracked, env_label, short
from .deploys_store import FAILED, DeployStore, iso, parse_ts, utcnow

log = logging.getLogger("tanayos.deploys")

router = APIRouter(prefix="/api/integrations/deploys", tags=["deploys"])

GIT_INTERVAL_S = float(os.environ.get("TANAYOS_DEPLOYS_GIT_S", "120"))
FETCH_INTERVAL_S = float(os.environ.get("TANAYOS_DEPLOYS_FETCH_S", "600"))
GITHUB_INTERVAL_S = float(os.environ.get("TANAYOS_DEPLOYS_POLL_S", "150"))
GITHUB_FAST_S = 60.0
GITHUB_SLOW_S = 600.0
REFRESH_MIN_S = 20.0
ALERT_MAX_AGE = timedelta(days=7)
BUSY_STAGES = {"queued", "agent_running", "checking", "starting_server", "pushing", "promoting"}
VERCEL_SECRET = "vercel"
DEFAULT_WEB_URL = "http://127.0.0.1:4100"


# ====================================================================== runtime
class DeploysRuntime:
    def __init__(self, data_dir: Path, *, client: GitHubClient | None = None, sender: Any = "default",
                 web_url: str = DEFAULT_WEB_URL, vercel_transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.store = DeployStore(self.data_dir / "deploys.sqlite")
        self.client = client or GitHubClient(self.store)
        self.vercel_transport = vercel_transport
        if sender == "default":
            from tanayos_core import notify as core_notify

            def sender(title, message, *, open_url=None, group=None):  # noqa: E306
                return core_notify.macos_notify(title, message, open_url=open_url, group=group)
        self.orch = None
        self.monitor = DeployMonitor(self.store, self.client, sender=sender, enabled_fn=self._globally_enabled,
                                     web_url=web_url, vercel_lookup=self._vercel_lookup)
        self._origin_cache: dict[str, str | None] = {}
        self._fetch: dict[str, dict[str, Any]] = {}  # project id -> {at: monotonic, at_iso, error}
        self._me_names: set[str] | None = None
        self.last_poll_at: str | None = None
        self.last_git_at: str | None = None
        self.poll_errors: dict[str, str] = {}
        self._last_refresh = 0.0
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ settings / helpers
    def _globally_enabled(self) -> bool:
        notifier = getattr(self.orch, "notifier", None) if self.orch is not None else None
        try:
            return bool(notifier.settings.get()["enabled"]) if notifier is not None else True
        except Exception:
            return True

    def me_names(self) -> set[str]:
        if self._me_names is None:
            names: set[str] = set()
            try:
                p = subprocess.run(["git", "config", "--global", "user.name"], capture_output=True, text=True, timeout=5)
                if p.returncode == 0 and p.stdout.strip():
                    names.add(p.stdout.strip())
            except (OSError, subprocess.SubprocessError):
                pass
            extra = os.environ.get("TANAYOS_GIT_IDENTITIES", "")
            names |= {n.strip() for n in extra.split(",") if n.strip()}
            self._me_names = names
        return self._me_names

    def origin(self, path: str) -> str | None:
        if path not in self._origin_cache:
            self._origin_cache[path] = deploys_git.origin_url(path) if deploys_git.is_repo(path) else None
        return self._origin_cache[path]

    def repo_for(self, cfg) -> tuple[str | None, str]:
        """(owner/repo, source) — settings override, then projects/<id>.yaml `repository`, then git origin."""
        over = self.store.settings()["repos"].get(cfg.id)
        if over is not None:
            return (parse_repo(over), "settings") if over else (None, "disabled")
        if getattr(cfg, "repository", None):
            r = parse_repo(cfg.repository)
            if r:
                return r, "project"
        r = parse_repo(self.origin(cfg.path)) if cfg.path else None
        return (r, "origin") if r else (None, "none")

    @staticmethod
    def archived(orch, pid: str) -> bool:
        try:
            row = orch.db.project_row(pid)
            return bool(row) and str(row["status"]).upper() == "ARCHIVED"
        except Exception:
            return False

    def tracked(self, orch) -> list[Tracked]:
        out, mapping = [], {}
        settings = self.store.settings()
        for cfg in orch.project_configs():
            if self.archived(orch, cfg.id):
                continue
            repo, _ = self.repo_for(cfg)
            if not repo:
                continue
            mapping[cfg.id] = repo
            out.append(Tracked(project_id=cfg.id, name=cfg.name, repo=repo, path=cfg.path,
                               branches=settings["branches"].get(cfg.id) or None, me_names=self.me_names()))
        if mapping:
            known = self.store.kv_get("project_repos", {}) or {}
            known.update(mapping)
            self.store.kv_set("project_repos", known)
        return out

    def repo_of(self, pid: str) -> str | None:
        return (self.store.kv_get("project_repos", {}) or {}).get(pid)

    # ------------------------------------------------------------------ local git
    def _busy(self, orch, cfg) -> bool:
        try:
            from ..ship import ship_enabled

            return ship_enabled(cfg) and orch.ship.state(cfg).stage in BUSY_STAGES
        except Exception:
            return False

    def git_one(self, orch, cfg, *, allow_fetch: bool = True, force_fetch: bool = False) -> dict[str, Any] | None:
        if not cfg.path or not deploys_git.is_repo(cfg.path):
            return None
        meta = self._fetch.setdefault(cfg.id, {"at": 0.0, "at_iso": None, "error": None})
        due = force_fetch or time.monotonic() - meta["at"] >= FETCH_INTERVAL_S
        if allow_fetch and due and self.origin(cfg.path) and not self._busy(orch, cfg):
            ok, err = deploys_git.fetch(cfg.path)
            meta.update(at=time.monotonic(), at_iso=iso() if ok else meta["at_iso"], error=None if ok else err)
        snap = deploys_git.compute(cfg.path, last_fetch_at=meta["at_iso"], fetch_error=meta["error"])
        snap.update(project_id=cfg.id, name=cfg.name)
        self.store.set_git(cfg.id, snap)
        return snap

    async def refresh_git(self, orch, *, allow_fetch: bool = True, force_fetch: bool = False) -> None:
        for cfg in orch.project_configs():
            if self.archived(orch, cfg.id):
                continue
            try:
                await asyncio.to_thread(self.git_one, orch, cfg, allow_fetch=allow_fetch, force_fetch=force_fetch)
            except Exception as exc:
                log.error("git awareness for %s failed: %r", cfg.id, exc)
        self.last_git_at = iso()

    # ------------------------------------------------------------------ GitHub
    async def poll_github(self, orch) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        async with self._lock:
            seen: set[str] = set()
            for t in self.tracked(orch):
                if t.repo in seen:
                    continue
                seen.add(t.repo)
                try:
                    sent += await self.monitor.poll(t)
                    self.poll_errors.pop(t.repo, None)
                except RateLimited as exc:
                    self.poll_errors[t.repo] = str(exc)
                    break
                except NotAuthed as exc:
                    self.poll_errors[t.repo] = str(exc)
                    break
                except GitHubError as exc:
                    self.poll_errors[t.repo] = str(exc)
                except Exception as exc:
                    log.exception("deploy poll for %s failed", t.repo)
                    self.poll_errors[t.repo] = repr(exc)
            self.last_poll_at = iso()
        return sent

    def github_interval(self, orch) -> float:
        if self.client.rate_low():
            return GITHUB_SLOW_S
        try:
            if any(self.monitor.inflight(r) for r in {t.repo for t in self.tracked(orch)}):
                return GITHUB_FAST_S
        except Exception:
            pass
        return GITHUB_INTERVAL_S

    # ------------------------------------------------------------------ Vercel (optional)
    async def _vercel_lookup(self, row: dict[str, Any]) -> dict[str, Any] | None:
        token = vercel_token()
        url = row.get("url") or ""
        host = urlparse(url).hostname if url.startswith("http") else None
        if not token or not host or not host.endswith(".vercel.app"):
            return None
        team = self.store.settings().get("vercel_team") or ""
        params = {"teamId" if team.startswith("team_") else "slug": team} if team else {}
        async with httpx.AsyncClient(transport=self.vercel_transport, timeout=15.0) as c:
            r = await c.get(f"https://api.vercel.com/v13/deployments/{host}", params=params,
                            headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            return None
        d = r.json()
        meta = d.get("meta") or {}
        return {"error": d.get("errorMessage") or d.get("errorCode"), "branch": meta.get("githubCommitRef"),
                "author": meta.get("githubCommitAuthorLogin"), "state": d.get("readyState")}

    # ------------------------------------------------------------------ views
    def project_view(self, orch, pid: str) -> dict[str, Any]:
        cfg = orch.project_config(pid)
        if cfg is None:
            raise KeyError(pid)
        repo, source = self.repo_for(cfg)
        repos = [repo] if repo else []
        st = self.store.repo_state(repo) if repo else None
        return {
            "project_id": pid, "name": cfg.name, "repo": repo, "repo_source": source,
            "repo_url": f"https://github.com/{repo}" if repo else None,
            "default_branch": (st or {}).get("default_branch"),
            "watched_branches": self.store.settings()["branches"].get(pid) or _watched_from_state(st),
            "heads": self.store.heads(repo) if repo else {},
            "git": self.store.git(pid),
            "deploys": [_deploy_out(d) for d in self.store.deploys(repos, limit=20)],
            "pushes": self.store.pushes(repos, limit=20),
            "merges": self.store.merges(repos, limit=10),
            "checks": self.store.head_checks(repo) if repo else [],
            "alerts": project_alerts(pid),
            "error": self.poll_errors.get(repo) if repo else None,
            "last_poll_at": self.last_poll_at,
        }


def _watched_from_state(st: dict[str, Any] | None) -> list[str]:
    if not st:
        return []
    names = set(st.get("branches") or [])
    default = st.get("default_branch") or "main"
    return list(dict.fromkeys([default] + [b for b in ("main", "master", "staging", "production") if b in names]))


def _deploy_out(d: dict[str, Any]) -> dict[str, Any]:
    d = dict(d)
    d["env"] = env_label(d.get("environment"), bool(d.get("production")))
    d["short_sha"] = short(d.get("sha"))
    return d


def vercel_token() -> str | None:
    try:
        from ..secrets_store import get_secret

        return get_secret(VERCEL_SECRET) or None
    except Exception:
        return None


_runtime: DeploysRuntime | None = None


def runtime(orch=None) -> DeploysRuntime:
    """The process-wide runtime (created on first use from the orchestrator's data dir)."""
    global _runtime
    if _runtime is not None and orch is not None and _runtime.data_dir != Path(orch.settings.data_dir) \
            and getattr(_runtime, "orch", None) is not None:
        _runtime = None  # a different orchestrator (tests): never write into another data dir
    if _runtime is None:
        if orch is not None:
            data_dir = Path(orch.settings.data_dir)
            web = (orch.settings.get("TANAYOS_WEB_URL") or DEFAULT_WEB_URL)
        else:
            from ..settings import load_settings

            data_dir, web = Path(load_settings().data_dir), DEFAULT_WEB_URL
        _runtime = DeploysRuntime(data_dir, web_url=web)
    if orch is not None:
        _runtime.orch = orch
    return _runtime


def set_runtime(rt: DeploysRuntime | None) -> None:
    """Tests: install a runtime with a mocked GitHub client / sender."""
    global _runtime
    _runtime = rt


# ====================================================================== attention hook
def project_alerts(project_id: str) -> list[dict[str, Any]]:
    """Alerts for the attention system: currently a failed latest production deploy (within 7 days).
    [{kind: "deploy_failed", message, created_at, url, deploy_id, sha, author, source: "deploys"}]"""
    try:
        rt = runtime()
        repo = rt.repo_of(project_id)
        if not repo:
            return []
        latest = rt.store.latest_terminal(repo, production=True)
    except Exception as exc:
        log.error("project_alerts(%s) failed: %r", project_id, exc)
        return []
    if not latest or latest.get("state") not in FAILED:
        return []
    when = latest.get("finished_at") or latest.get("created_at")
    ts = parse_ts(when)
    if ts and utcnow() - ts > ALERT_MAX_AGE:
        return []
    who = latest.get("author") or "?"
    return [{
        "kind": "deploy_failed", "source": "deploys",
        "message": f"Production deploy failed — {short(latest.get('sha'))} by {who}"
                   + (f": {latest['error'][:100]}" if latest.get("error") else ""),
        "created_at": when, "url": latest.get("log_url") or latest.get("url"),
        "deploy_id": latest.get("id"), "sha": latest.get("sha"), "author": latest.get("author"),
    }]


# ====================================================================== background loop
async def start(orch) -> None:
    rt = runtime(orch)
    if os.environ.get("TANAYOS_DEPLOYS_DISABLED") == "1":
        return
    await asyncio.sleep(5)
    next_git = next_gh = 0.0
    while True:
        t = time.monotonic()
        if t >= next_git:
            await rt.refresh_git(orch)
            next_git = time.monotonic() + GIT_INTERVAL_S
        if t >= next_gh:
            try:
                await rt.poll_github(orch)
            except Exception:
                log.exception("deploy poll crashed")
            next_gh = time.monotonic() + rt.github_interval(orch)
        await asyncio.sleep(10)


# ====================================================================== REST
def _orch(request: Request):
    orch = getattr(request.app.state, "orch", None)
    if orch is None:
        raise HTTPException(503, "orchestrator not ready")
    return orch


def _repos_for(rt: DeploysRuntime, orch, project_id: str | None) -> list[str]:
    if project_id:
        cfg = orch.project_config(project_id)
        if cfg is None:
            raise HTTPException(404, f"unknown project {project_id}")
        repo, _ = rt.repo_for(cfg)
        return [repo] if repo else []
    return sorted({t.repo for t in rt.tracked(orch)})


@router.get("/status")
async def status(request: Request) -> dict[str, Any]:
    orch = _orch(request)
    rt = runtime(orch)
    repos = []
    for cfg in orch.project_configs():
        repo, source = rt.repo_for(cfg)
        st = rt.store.repo_state(repo) if repo else None
        repos.append({"project_id": cfg.id, "name": cfg.name, "repo": repo, "source": source,
                      "archived": rt.archived(orch, cfg.id), "is_git": deploys_git.is_repo(cfg.path),
                      "branches": rt.store.settings()["branches"].get(cfg.id) or _watched_from_state(st),
                      "error": rt.poll_errors.get(repo) if repo else None,
                      "alerts": len(project_alerts(cfg.id))})
    return {
        "gh": {"installed": find_gh() is not None, "authed": bool(await asyncio.to_thread(rt.client.token)),
               "login": rt.client._login},
        "rate": rt.client.rate, "requests": rt.client.requests, "not_modified": rt.client.not_modified,
        "settings": rt.store.settings(), "vercel_token": vercel_token() is not None,
        "repos": repos, "last_poll_at": rt.last_poll_at, "last_git_at": rt.last_git_at,
        "recent_notifications": list(reversed(rt.monitor.sent[-10:])),
    }


@router.get("/git")
async def git_all(request: Request, refresh: bool = False) -> dict[str, Any]:
    orch = _orch(request)
    rt = runtime(orch)
    if refresh:
        await rt.refresh_git(orch, allow_fetch=False)
    snaps = rt.store.all_git()
    live = {c.id for c in orch.project_configs() if not rt.archived(orch, c.id)}
    if not snaps and not refresh:
        await rt.refresh_git(orch, allow_fetch=False)
        snaps = rt.store.all_git()
    return {"projects": {k: v for k, v in snaps.items() if k in live}, "updated_at": rt.last_git_at}


@router.get("/projects/{project_id}")
async def project(project_id: str, request: Request) -> dict[str, Any]:
    orch = _orch(request)
    rt = runtime(orch)
    cfg = orch.project_config(project_id)
    if cfg is None:
        raise HTTPException(404, f"unknown project {project_id}")
    if rt.store.git(project_id) is None:
        await asyncio.to_thread(rt.git_one, orch, cfg, allow_fetch=False)
    return rt.project_view(orch, project_id)


@router.get("/deploys")
async def deploys(request: Request, project_id: str | None = None, limit: int = 30,
                  environment: str | None = None) -> list[dict[str, Any]]:
    orch = _orch(request)
    rt = runtime(orch)
    return [_deploy_out(d) for d in rt.store.deploys(_repos_for(rt, orch, project_id), limit=min(limit, 200),
                                                     environment=environment)]


@router.get("/pushes")
async def pushes(request: Request, project_id: str | None = None, others: bool = False,
                 limit: int = 30) -> list[dict[str, Any]]:
    orch = _orch(request)
    rt = runtime(orch)
    return rt.store.pushes(_repos_for(rt, orch, project_id), limit=min(limit, 200), others_only=others)


@router.get("/alerts")
async def alerts(request: Request) -> dict[str, list[dict[str, Any]]]:
    orch = _orch(request)
    runtime(orch)
    out = {c.id: project_alerts(c.id) for c in orch.project_configs()}
    return {k: v for k, v in out.items() if v}


@router.get("/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    return runtime(_orch(request)).store.settings()


@router.put("/settings")
async def put_settings(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    rt = runtime(_orch(request))
    repos = body.get("repos")
    if isinstance(repos, dict):
        for pid, r in repos.items():
            if r and not parse_repo(str(r)):
                raise HTTPException(400, f"not a GitHub repo: {r!r} (use owner/repo)")
    try:
        return rt.store.update_settings(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/vercel-token")
async def put_vercel_token(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    runtime(_orch(request))
    token = str(body.get("token") or "").strip()
    if not token or len(token) < 8 or any(c.isspace() for c in token):
        raise HTTPException(400, "paste a Vercel access token")
    from ..secrets_store import set_secret

    await asyncio.to_thread(set_secret, VERCEL_SECRET, token)
    return {"vercel_token": True}


@router.delete("/vercel-token")
async def delete_vercel_token(request: Request) -> dict[str, Any]:
    runtime(_orch(request))
    from ..secrets_store import delete_secret

    await asyncio.to_thread(delete_secret, VERCEL_SECRET)
    return {"vercel_token": False}


@router.post("/refresh")
async def refresh(request: Request, body: dict[str, Any] | None = Body(None)) -> dict[str, Any]:
    orch = _orch(request)
    rt = runtime(orch)
    if time.monotonic() - rt._last_refresh < REFRESH_MIN_S:
        return {"ok": False, "throttled": True, "last_poll_at": rt.last_poll_at}
    rt._last_refresh = time.monotonic()
    fetch = bool((body or {}).get("fetch"))
    await rt.refresh_git(orch, allow_fetch=fetch, force_fetch=fetch)
    sent = await rt.poll_github(orch)
    return {"ok": True, "notified": len(sent), "last_poll_at": rt.last_poll_at, "errors": rt.poll_errors}


# ====================================================================== briefing
def _ago(ts: str | None, now: datetime | None = None) -> str:
    t = parse_ts(ts)
    if not t:
        return "?"
    s = max(0, int(((now or utcnow()) - t).total_seconds()))
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def _deploy_tally(ds: list[dict[str, Any]]) -> str:
    parts = []
    for env in ("production", "preview"):
        sub = [d for d in ds if env_label(d.get("environment"), bool(d.get("production"))) == env]
        if not sub:
            continue
        ok = sum(1 for d in sub if d.get("state") in ("success", "inactive"))
        bad = sum(1 for d in sub if d.get("state") in FAILED)
        run = len(sub) - ok - bad
        bits = [f"{ok} ✓"] + ([f"{bad} ✗"] if bad else []) + ([f"{run} running"] if run else [])
        parts.append(f"{env} {' '.join(bits)}")
    return " · ".join(parts)


async def briefing(orch) -> dict[str, Any] | None:
    rt = runtime(orch)
    since = iso(utcnow() - timedelta(hours=24))
    lines: list[str] = []
    items: list[dict[str, Any]] = []
    tracked = {t.project_id: t for t in rt.tracked(orch)}
    for pid, t in tracked.items():
        for a in project_alerts(pid):
            lines.append(f"⚠ {t.name}: {a['message']}")
            items.append({"kind": "deploy_failed", "project_id": pid, **a})
    for pid, snap in sorted(rt.store.all_git().items()):
        if rt.archived(orch, pid) or not snap.get("is_repo") or not snap.get("summary"):
            continue
        lines.append(f"{snap.get('name') or pid}: {'; '.join(snap['summary'][:3])}")
    for pid, t in tracked.items():
        ds = rt.store.deploys([t.repo], since=since, limit=100)
        if ds:
            latest = next((d for d in ds if d.get("production")), ds[0])
            lines.append(f"{t.name} deploys since yesterday: {_deploy_tally(ds)} — latest "
                         f"{env_label(latest.get('environment'), bool(latest.get('production')))} "
                         f"{latest.get('state')} ({short(latest.get('sha'))} by {latest.get('author') or '?'})")
        for p in rt.store.pushes([t.repo], since=since, others_only=True, limit=5):
            others = ", ".join(c["author"] for c in p["commits"] if not c.get("mine")) or ", ".join(p["authors"])
            others = ", ".join(dict.fromkeys(others.split(", ")))
            lines.append(f"{t.name}: {others} pushed {p['count']}{'+' if p['more'] else ''} commit"
                         f"{'s' if p['count'] != 1 else ''} to {p['branch']} ({_ago(p['detected_at'])})")
    if not lines:
        return None
    return {"title": "Code", "lines": lines, "items": items, "priority": 30 if items else 45}


def context(orch, *, project: str | None = None, topic: str | None = None, message: str = "") -> str:
    pid = project or topic
    if not pid:
        return ""
    alerts_ = project_alerts(pid)
    return f"Deploys: {alerts_[0]['message']} (TanayOS deploy tracker)." if alerts_ else ""


# ====================================================================== doctor
async def doctor(orch) -> list[dict[str, Any]]:
    rt = runtime(orch)
    out: list[dict[str, Any]] = []
    gh = find_gh()
    out.append({"name": "GitHub CLI (gh)", "ok": gh is not None, "detail": gh or "not found",
                **({} if gh else {"fix": "brew install gh && gh auth login"})})
    if not gh:
        return out
    try:
        login = await rt.client.login()
        out.append({"name": "gh logged in", "ok": bool(login), "detail": f"as {login}"})
    except NotAuthed as exc:
        out.append({"name": "gh logged in", "ok": False, "detail": str(exc), "fix": "gh auth login"})
        return out
    except GitHubError as exc:
        out.append({"name": "gh logged in", "ok": False, "detail": str(exc)})
        return out
    try:
        core = await rt.client.rate_limit()
        rem, lim = core.get("remaining", 0), core.get("limit", 0)
        reset = datetime.fromtimestamp(core.get("reset", 0)).strftime("%H:%M") if core.get("reset") else "?"
        out.append({"name": "GitHub rate limit", "ok": rem > 300,
                    "detail": f"{rem:,}/{lim:,} left (resets {reset}); {rt.client.not_modified} of "
                              f"{rt.client.requests} requests were free 304s"})
    except GitHubError as exc:
        out.append({"name": "GitHub rate limit", "ok": False, "detail": str(exc)})
    for t in rt.tracked(orch):
        err = rt.poll_errors.get(t.repo)
        out.append({"name": f"Deploy tracking: {t.repo}", "ok": err is None,
                    "detail": err or f"{t.name} · last poll {_ago(rt.last_poll_at) if rt.last_poll_at else 'pending'}"})
    return out


# ====================================================================== chat
_IMPERATIVE = re.compile(r"^\s*(please\s+|pls\s+)?(go ahead and\s+)?(deploy|push|promote|ship|merge|redeploy|roll ?back)\b"
                         r"|\b(can|could|would) you\s+(please\s+)?(deploy|push|promote|ship|merge|redeploy)\b", re.I)
_PUSH_Q = re.compile(
    r"\b(did|has|have)\s+(any ?one|any ?body|some ?one|some ?body|people|others?|(?!you\b|we\b|tanayos\b)\w+)\s+(else\s+)?push(ed)?\b"
    r"|\bwho\s+(else\s+)?pushed\b|\bany\s+(new\s+)?(pushes|commits)\b|\brecent\s+pushes\b"
    r"|\bpushes\s+(by|from)\s+(others|other people|anyone)\b|\bwhat\s+(got|was)\s+pushed\b", re.I)
_DEPLOY_Q = re.compile(
    r"\bdeploy(ment)?s?\s+status\b|\bstatus\s+of\s+(the\s+|my\s+)?(\w+\s+)?deploy"
    r"|\b(is|are|was|did|has)\b[^.?!]{0,40}\b(prod|production|staging|preview|vercel|site)\b[^.?!]{0,30}"
    r"\b(deployed|deploying|live|up|down|broken|failing|failed|green|building|ready)\b"
    r"|\b(did|has|have)\b[^.?!]{0,40}\bdeploy(ment|s)?\b[^.?!]{0,20}\b(fail|failed|succeed|succeeded|pass|passed|finish"
    r"|finished|work|worked|go through|gone through)"
    r"|\b(last|latest|recent|current)\s+(prod(uction)?\s+|preview\s+)?deploy(ment)?s?\b"
    r"|\bany\s+(failed\s+)?deploy(ment)?s?\b|\bdeploys?\s+(failing|broken|failed)\b"
    r"|\bhow\s+(is|are)\s+(the\s+)?deploy|\bwhat'?s\s+(the\s+)?deploy", re.I)


def _projects_for_chat(rt: DeploysRuntime, orch, req, decision) -> list[Tracked]:
    tracked = rt.tracked(orch)
    by_id = {t.project_id: t for t in tracked}
    pid = getattr(decision, "project", None)
    if pid and pid in by_id:
        return [by_id[pid]]
    words = re.findall(r"[a-z0-9][a-z0-9 _-]*", req.message.lower())
    text = " ".join(words)
    for t in tracked:
        cfg = orch.project_config(t.project_id)
        names = [t.name.lower(), t.project_id] + [a.lower() for a in (cfg.aliases if cfg else [])]
        if any(re.search(rf"\b{re.escape(n)}\b", text) for n in names if n):
            return [t]
    return tracked


def _reply(req, decision, content: str) -> ChatMessage:
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content, provider="system",
                       route=decision)


def answer_pushes(rt: DeploysRuntime, targets: list[Tracked], message: str) -> str:
    hours = 24 * 7 if re.search(r"\bweek\b", message, re.I) else 24
    since = iso(utcnow() - timedelta(hours=hours))
    span = "this week" if hours > 24 else "in the last 24h"
    lines, any_other = [], False
    for t in targets:
        ps = rt.store.pushes([t.repo], since=since, others_only=True, limit=10)
        if ps:
            any_other = True
            for p in ps:
                who = ", ".join(dict.fromkeys(c["author"] for c in p["commits"] if not c.get("mine"))) or "someone"
                n = f"{p['count']}{'+' if p['more'] else ''}"
                first = p["commits"][0]["message"][:70] if p["commits"] else ""
                lines.append(f"- {t.name}: {who} pushed {n} commit{'s' if p['count'] != 1 else ''} to "
                             f"{p['branch']} {_ago(p['detected_at'])}" + (f" — “{first}”" if first else ""))
        else:
            last = rt.store.pushes([t.repo], limit=1)
            tail = ""
            if last:
                p = last[0]
                who = "you" if not p["by_others"] else ", ".join(p["authors"])
                tail = f" (last push I saw: {who} → {p['branch']}, {_ago(p['detected_at'])})"
            lines.append(f"- {t.name}: nobody else pushed {span}{tail}")
    if not targets:
        return "I'm not tracking any GitHub repos yet — check Integrations → Deploys."
    head = "Yes —" if any_other else "No —"
    return f"{head} pushes by others {span}:\n" + "\n".join(lines)


def answer_deploys(rt: DeploysRuntime, targets: list[Tracked]) -> str:
    if not targets:
        return "I'm not tracking any GitHub repos yet — check Integrations → Deploys."
    out = []
    for t in targets:
        ds = rt.store.deploys([t.repo], limit=30)
        checks = rt.store.head_checks(t.repo)
        if not ds and not checks:
            out.append(f"**{t.name}** ({t.repo}): no deploys tracked yet.")
            continue
        lines = [f"**{t.name}** ({t.repo})"]
        prod = next((d for d in ds if d.get("production")), None)
        if prod:
            lines.append(_deploy_line("Production", prod))
            if prod.get("state") not in FAILED:
                lastfail = next((d for d in ds if d.get("production") and d.get("state") in FAILED), None)
                if lastfail:
                    lines.append(f"  (last failure: {short(lastfail.get('sha'))} {_ago(lastfail.get('finished_at'))})")
        prev = next((d for d in ds if not d.get("production")), None)
        if prev:
            lines.append(_deploy_line(f"Preview{(' · ' + prev['branch']) if prev.get('branch') else ''}", prev))
        for c in checks:
            if c.get("state"):
                lines.append(f"- Checks on {c['branch']} ({short(c['sha'])}): {c['state']}")
        out.append("\n".join(lines))
    return "\n\n".join(out)


def _deploy_line(label: str, d: dict[str, Any]) -> str:
    state = d.get("state") or "pending"
    icon = {"success": "✓", "inactive": "✓", "failure": "✗", "error": "✗"}.get(state, "…")
    word = {"inactive": "success (superseded)", "failure": "FAILED", "error": "FAILED",
            "in_progress": "building", "queued": "queued", "pending": "pending"}.get(state, state)
    when = _ago(d.get("finished_at") or d.get("created_at"))
    url = f" — {d['url']}" if d.get("url") else ""
    return f"- {label}: {icon} {word} · {short(d.get('sha'))} by {d.get('author') or '?'}, {when}{url}"


async def handle_chat(orch, req, decision):
    msg = req.message or ""
    if _IMPERATIVE.search(msg):
        return None
    is_push, is_deploy = bool(_PUSH_Q.search(msg)), bool(_DEPLOY_Q.search(msg))
    if not (is_push or is_deploy):
        return None
    rt = runtime(orch)
    targets = _projects_for_chat(rt, orch, req, decision)
    parts = []
    if is_push:
        parts.append(answer_pushes(rt, targets, msg))
    if is_deploy:
        parts.append(answer_deploys(rt, targets))
    if rt.last_poll_at:
        parts.append(f"_(GitHub checked {_ago(rt.last_poll_at)})_")
    return _reply(req, decision, "\n\n".join(parts))


__all__ = ["router", "start", "briefing", "context", "doctor", "handle_chat", "project_alerts", "runtime",
           "set_runtime", "DeploysRuntime"]
