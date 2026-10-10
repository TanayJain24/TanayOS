"""GitHub REST client for the deploys integration.

- Token: `gh auth token` at runtime (cached in memory for 15 minutes, never logged or stored).
- Every GET is conditional: the ETag + body of the last 200 are kept in deploys.sqlite and sent back as If-None-Match;
  a 304 reuses the stored body and does not count against the primary rate limit.
- X-RateLimit-* headers are tracked; below RESERVE remaining requests the client refuses (RateLimited) until reset,
  so TanayOS never starves the user's own `gh` / git usage.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from typing import Any, Callable
from urllib.parse import urlencode

import httpx

from .deploys_store import DeployStore

log = logging.getLogger("tanayos.deploys.github")

API = "https://api.github.com"
RESERVE = 150          # never go below this many remaining requests
LOW_WATER = 600        # below this the monitor polls less often
TOKEN_TTL_S = 15 * 60
_GH_PATHS = ("/opt/homebrew/bin/gh", "/usr/local/bin/gh")


class GitHubError(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class RateLimited(GitHubError):
    pass


class NotAuthed(GitHubError):
    pass


def find_gh() -> str | None:
    found = shutil.which("gh")
    if found:
        return found
    return next((p for p in _GH_PATHS if os.access(p, os.X_OK)), None)


def gh_token() -> str | None:
    """The gh CLI's token (keyring), or None. Never log the return value."""
    gh = find_gh()
    if not gh:
        return None
    try:
        p = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    tok = p.stdout.strip()
    return tok if p.returncode == 0 and tok else None


_REPO_RE = re.compile(r"github\.com[:/]+([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def parse_repo(s: str | None) -> str | None:
    """'https://github.com/o/r.git' | 'git@github.com:o/r.git' | 'github.com/o/r' | 'o/r' -> 'o/r'."""
    if not s:
        return None
    s = s.strip()
    m = _REPO_RE.search(s)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", s):
        return s[:-4] if s.endswith(".git") else s
    return None


class GitHubClient:
    def __init__(self, store: DeployStore, *, token_fn: Callable[[], str | None] = gh_token,
                 transport: httpx.AsyncBaseTransport | None = None, base_url: str = API) -> None:
        self.store = store
        self.token_fn = token_fn
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._token: str | None = None
        self._token_at = 0.0
        self.rate: dict[str, int] = {}  # limit, remaining, reset (epoch s), used
        self.requests = 0       # network requests made (incl. 304s)
        self.not_modified = 0   # 304s (free)
        self.last_error: str | None = None
        self._login: str | None = None

    # ------------------------------------------------------------------ plumbing
    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(transport=self._transport, timeout=20.0, follow_redirects=True,
                                             headers={"Accept": "application/vnd.github+json",
                                                      "X-GitHub-Api-Version": "2022-11-28",
                                                      "User-Agent": "TanayOS-deploys"})
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def token(self, *, refresh: bool = False) -> str | None:
        if refresh or not self._token or time.monotonic() - self._token_at > TOKEN_TTL_S:
            self._token = self.token_fn()
            self._token_at = time.monotonic()
        return self._token

    def rate_ok(self) -> bool:
        rem, reset = self.rate.get("remaining"), self.rate.get("reset", 0)
        if rem is None or rem > RESERVE:
            return True
        return time.time() >= reset

    def rate_low(self) -> bool:
        rem = self.rate.get("remaining")
        return rem is not None and rem < LOW_WATER and time.time() < self.rate.get("reset", 0)

    def _note_rate(self, resp: httpx.Response) -> None:
        for h, k in (("x-ratelimit-limit", "limit"), ("x-ratelimit-remaining", "remaining"),
                     ("x-ratelimit-reset", "reset"), ("x-ratelimit-used", "used")):
            v = resp.headers.get(h)
            if v is not None:
                try:
                    self.rate[k] = int(v)
                except ValueError:
                    pass

    def url(self, path: str, params: dict[str, Any] | None = None) -> str:
        u = path if path.startswith("http") else f"{self.base_url}/{path.lstrip('/')}"
        if params:
            u += ("&" if "?" in u else "?") + urlencode(sorted(params.items()))
        return u

    async def get(self, path: str, params: dict[str, Any] | None = None, *, conditional: bool = True) -> Any:
        """GET JSON (conditional). Raises NotAuthed / RateLimited / GitHubError."""
        if not self.rate_ok():
            raise RateLimited("GitHub rate limit reserve reached; waiting for reset", 403)
        tok = self.token()
        if not tok:
            raise NotAuthed("gh is not logged in (run `gh auth login`)", 401)
        url = self.url(path, params)
        cached = self.store.etag_get(url) if conditional else None
        headers = {"Authorization": f"Bearer {tok}"}
        if cached:
            headers["If-None-Match"] = cached[0]
        try:
            resp = await self._http().get(url, headers=headers)
        except httpx.HTTPError as exc:
            self.last_error = f"network: {type(exc).__name__}"
            raise GitHubError(self.last_error) from exc
        self.requests += 1
        self._note_rate(resp)
        if resp.status_code == 304 and cached:
            self.not_modified += 1
            return cached[1]
        if resp.status_code == 401:
            self.token(refresh=True)
            self.last_error = "GitHub rejected the gh token (401)"
            raise NotAuthed(self.last_error, 401)
        if resp.status_code in (403, 429) and (self.rate.get("remaining") == 0 or "rate limit" in resp.text.lower()):
            self.last_error = "GitHub rate limit hit"
            raise RateLimited(self.last_error, resp.status_code)
        if resp.status_code >= 400:
            self.last_error = f"GitHub {resp.status_code} for {path}"
            raise GitHubError(self.last_error, resp.status_code)
        self.last_error = None
        data = resp.json() if resp.content else None
        etag = resp.headers.get("etag")
        if conditional and etag:
            self.store.etag_set(url, etag, data)
        return data

    # ------------------------------------------------------------------ endpoints
    async def login(self) -> str | None:
        if self._login is None:
            me = await self.get("/user")
            self._login = (me or {}).get("login")
        return self._login

    async def repo(self, repo: str) -> dict[str, Any]:
        return await self.get(f"/repos/{repo}")

    async def branches(self, repo: str) -> list[str]:
        data = await self.get(f"/repos/{repo}/branches", {"per_page": 100})
        return [b.get("name") for b in data or [] if b.get("name")]

    async def commits(self, repo: str, branch: str, per_page: int = 30) -> list[dict[str, Any]]:
        return await self.get(f"/repos/{repo}/commits", {"sha": branch, "per_page": per_page}) or []

    async def commit(self, repo: str, sha: str) -> dict[str, Any]:
        return await self.get(f"/repos/{repo}/commits/{sha}")

    async def closed_pulls(self, repo: str, per_page: int = 15) -> list[dict[str, Any]]:
        return await self.get(f"/repos/{repo}/pulls", {"state": "closed", "sort": "updated", "direction": "desc",
                                                       "per_page": per_page}) or []

    async def pull(self, repo: str, number: int) -> dict[str, Any]:
        return await self.get(f"/repos/{repo}/pulls/{number}")

    async def deployments(self, repo: str, per_page: int = 20) -> list[dict[str, Any]]:
        return await self.get(f"/repos/{repo}/deployments", {"per_page": per_page}) or []

    async def deployment_statuses(self, repo: str, deploy_id: int, per_page: int = 10) -> list[dict[str, Any]]:
        return await self.get(f"/repos/{repo}/deployments/{deploy_id}/statuses", {"per_page": per_page}) or []

    async def combined_status(self, repo: str, sha: str) -> dict[str, Any]:
        return await self.get(f"/repos/{repo}/commits/{sha}/status") or {}

    async def check_runs(self, repo: str, sha: str) -> list[dict[str, Any]]:
        data = await self.get(f"/repos/{repo}/commits/{sha}/check-runs", {"per_page": 50}) or {}
        return data.get("check_runs") or []

    async def rate_limit(self) -> dict[str, Any]:
        data = await self.get("/rate_limit", conditional=False) or {}
        core = (data.get("resources") or {}).get("core") or {}
        for k in ("limit", "remaining", "reset", "used"):
            if k in core:
                self.rate[k] = int(core[k])
        return core


__all__ = ["GitHubClient", "GitHubError", "RateLimited", "NotAuthed", "gh_token", "find_gh", "parse_repo",
           "RESERVE", "LOW_WATER"]
