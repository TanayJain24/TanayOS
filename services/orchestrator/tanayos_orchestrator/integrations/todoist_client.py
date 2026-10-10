"""Minimal async Todoist client (personal API token, httpx).

Talks to Todoist's unified API v1 (https://api.todoist.com/api/v1), which replaced REST v2 + Sync v9 (both deprecated).
The endpoints used map 1:1 onto the old ones: /projects, /tasks, /tasks/{id}/close|reopen, /tasks/filter (REST
"?filter="), and /sync with an incremental sync_token. Responses are accepted both as bare lists (REST v2 style) and
as {"results": [...], "next_cursor": ...} pages (v1 style), so a TODOIST_API_BASE override to the old REST base still
mostly works.

Tests inject `transport=httpx.MockTransport(...)` (or set `todoist_client.TRANSPORT`) — no network.
"""
from __future__ import annotations

import json
import os
import uuid
from typing import Any

import httpx

API_BASE = os.environ.get("TODOIST_API_BASE", "https://api.todoist.com/api/v1").rstrip("/")
TIMEOUT_S = 15.0

# Test hook: when set, every TodoistClient without an explicit transport uses it.
TRANSPORT: httpx.AsyncBaseTransport | None = None


class TodoistError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class TodoistAuthError(TodoistError):
    """401/403: the token is wrong or revoked."""


def _results(data: Any) -> tuple[list[dict], str | None]:
    if isinstance(data, list):
        return data, None
    if isinstance(data, dict):
        res = data.get("results")
        if res is None:
            res = data.get("items") or []
        return list(res), data.get("next_cursor")
    return [], None


class TodoistClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None,
                 base_url: str | None = None, timeout: float = TIMEOUT_S) -> None:
        self.token = token
        self.base_url = (base_url or API_BASE).rstrip("/")
        self._transport = transport if transport is not None else TRANSPORT
        self.timeout = timeout

    # ------------------------------------------------------------------ http
    async def _request(self, method: str, path: str, *, params: dict | None = None, body: Any = None,
                       form: dict | None = None) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"}
        if method != "GET":
            headers["X-Request-Id"] = uuid.uuid4().hex  # Todoist de-duplicates retried writes on this
        try:
            async with httpx.AsyncClient(base_url=self.base_url, transport=self._transport,
                                         timeout=httpx.Timeout(self.timeout, connect=5.0)) as c:
                r = await c.request(method, path, params=params, json=body, data=form, headers=headers)
        except httpx.HTTPError as exc:
            raise TodoistError(f"Todoist unreachable: {exc!r}") from exc
        if r.status_code in (401, 403):
            raise TodoistAuthError("Todoist rejected the API token (401/403). Paste a fresh one from Settings → "
                                   "Integrations → Developer.", r.status_code)
        if r.status_code >= 400:
            raise TodoistError(f"Todoist {method} {path} → HTTP {r.status_code}: {r.text[:200]}", r.status_code)
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    async def _paged(self, path: str, params: dict | None = None, limit: int = 1000) -> list[dict]:
        out: list[dict] = []
        cursor: str | None = None
        while True:
            p = dict(params or {})
            if cursor:
                p["cursor"] = cursor
            rows, cursor = _results(await self._request("GET", path, params=p))
            out.extend(rows)
            if not cursor or len(out) >= limit:
                return out[:limit]

    # ------------------------------------------------------------------ projects
    async def projects(self) -> list[dict]:
        return await self._paged("/projects")

    async def create_project(self, name: str, parent_id: str | None = None) -> dict:
        body: dict[str, Any] = {"name": name}
        if parent_id:
            body["parent_id"] = parent_id
        return await self._request("POST", "/projects", body=body) or {}

    # ------------------------------------------------------------------ tasks
    async def create_task(self, **fields: Any) -> dict:
        body = {k: v for k, v in fields.items() if v not in (None, "", [])}
        return await self._request("POST", "/tasks", body=body) or {}

    async def get_task(self, task_id: str) -> dict | None:
        try:
            return await self._request("GET", f"/tasks/{task_id}")
        except TodoistError as exc:
            if exc.status == 404:
                return None
            raise

    async def close_task(self, task_id: str) -> None:
        await self._request("POST", f"/tasks/{task_id}/close")

    async def reopen_task(self, task_id: str) -> None:
        await self._request("POST", f"/tasks/{task_id}/reopen")

    async def active_tasks(self, limit: int = 300) -> list[dict]:
        return await self._paged("/tasks", limit=limit)

    async def filter_tasks(self, query: str, limit: int = 200) -> list[dict]:
        return await self._paged("/tasks/filter", {"query": query}, limit=limit)

    # ------------------------------------------------------------------ sync
    async def sync(self, sync_token: str = "*", resource_types: list[str] | None = None) -> dict:
        form = {"sync_token": sync_token or "*", "resource_types": json.dumps(resource_types or ["items"])}
        return await self._request("POST", "/sync", form=form) or {}


def task_url(task_id: str) -> str:
    return f"https://todoist.com/app/task/{task_id}"
