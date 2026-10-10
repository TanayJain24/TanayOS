"""Todoist integration — see integrations/__init__.py for the plug-in contract.

Auth: a personal API token the user pastes in Integrations → Todoist (Todoist Settings → Integrations → Developer).
Stored in the macOS Keychain under account "todoist" (secrets_store). Talks to Todoist API v1 (the unified
successor of REST v2 + Sync v9) via todoist_client.TodoistClient.

PUBLIC PYTHON API (for other integrations: school deadlines, gmail, briefing, ship reports)
-----------------------------------------------------------------------------------------
    from tanayos_orchestrator.integrations import todoist

    task = await todoist.add_task(
        orch, "CS373 HW4", description="Brightspace", project="school",   # TanayOS project id/alias,
        labels=["school"], due_date="2026-10-14",                          # Todoist project id or name
        priority=3, source="school", source_id="brightspace:12345")
    # -> {"id", "content", "url", "project_id", "due", "labels", "source", "source_id", "task_id",
    #     "completed", "existing"}   ("existing": True when (source, source_id) was already added — no API call)

    await todoist.complete_task(orch, source="school", source_id="brightspace:12345")   # or todoist_id=… / task_id=…
    todoist.is_connected(orch) -> bool
    todoist.find_link(orch, source=…, source_id=…) -> dict | None

- add_task is IDEMPOTENT on (source, source_id): call it every poll without creating duplicates. Always pass both
  for automated callers. Every task gets the label "tanayos" (configurable) plus `labels`.
- due_string is Todoist natural language ("tomorrow 5pm", "every monday"); due_date is "YYYY-MM-DD". If Todoist
  can't parse due_string the task is still created, with the phrase put in the description.
- priority uses Todoist's API scale: 4 = p1 (urgent) … 1 = p4 (normal).
- project: a TanayOS project id/alias → mapped Todoist project (auto-created as "TanayOS / <Name>" unless the user
  picked one in the card); otherwise a Todoist project id or name; None → Inbox.
- Raises TodoistNotConnected (a TodoistError) when no token is configured; other TodoistError on API failures.
- task_id= links the Todoist task to a TanayOS task (two-way completion).

TWO-WAY SYNC with TanayOS tasks (start()): new TanayOS tasks → Todoist (sync_mode "all"; "remind" = only chat
reminders; "off"), TanayOS DONE → closed in Todoist, and Todoist completions (polled every 2 min via /sync with an
incremental sync_token) → TanayOS task DONE through Orchestrator.update_task.

REST (/api/integrations/todoist): GET status · PUT/DELETE token · POST test · GET projects · PUT settings ·
PUT mapping · POST mapping/{project_id}/auto · POST sync · POST tasks · GET report-offers ·
GET/POST from-report/{project_id}.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from datetime import date, datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from tanayos_core.models import ChatMessage, Event, Task, TaskStatus

from .. import secrets_store
from . import todoist_nlp as nlp
from .todoist_client import TodoistAuthError, TodoistClient, TodoistError, task_url
from .todoist_store import SYNC_MODES, TodoistStore, utcnow

log = logging.getLogger("tanayos.integrations.todoist")

SECRET_KEY = "todoist"
POLL_S = float(os.environ.get("TANAYOS_TODOIST_POLL_S", "120"))
TOKEN_CHECK_TTL_S = 6 * 3600
PROJECTS_TTL_S = 600
ROOT_PROJECT_NAME = "TanayOS"
WEB_URL = os.environ.get("TANAYOS_WEB_URL", "http://127.0.0.1:4100")


class TodoistNotConnected(TodoistError):
    def __init__(self) -> None:
        super().__init__("Todoist isn't connected: paste an API token in Integrations → Todoist.", None)


# ---------------------------------------------------------------------------------------------- runtime state
class _Runtime:
    def __init__(self, orch) -> None:
        self.store = TodoistStore(orch.settings.data_dir)
        self.locks: dict[str, asyncio.Lock] = {}
        self.token: str | None = None
        self.token_loaded = False
        self.projects: list[dict] = []
        self.projects_at = 0.0
        self.sync_lock: asyncio.Lock | None = None

    def lock(self, key: str) -> asyncio.Lock:
        lk = self.locks.get(key)
        if lk is None:
            lk = self.locks[key] = asyncio.Lock()
        return lk


def _rt(orch) -> _Runtime:
    rt = getattr(orch, "_todoist_rt", None)
    if rt is None:
        rt = _Runtime(orch)
        setattr(orch, "_todoist_rt", rt)
    return rt


def store(orch) -> TodoistStore:
    return _rt(orch).store


def get_token(orch) -> str | None:
    rt = _rt(orch)
    if not rt.token_loaded:
        try:
            rt.token = secrets_store.get_secret(SECRET_KEY) or None
        except Exception as exc:  # noqa: BLE001
            log.error("could not read Todoist token: %r", exc)
            rt.token = None
        rt.token_loaded = True
    return rt.token


def set_token(orch, token: str | None) -> None:
    rt = _rt(orch)
    if token:
        secrets_store.set_secret(SECRET_KEY, token)
    else:
        secrets_store.delete_secret(SECRET_KEY)
    rt.token, rt.token_loaded = (token or None), True
    rt.projects, rt.projects_at = [], 0.0


def is_connected(orch) -> bool:
    return bool(get_token(orch))


def client(orch) -> TodoistClient:
    token = get_token(orch)
    if not token:
        raise TodoistNotConnected()
    return TodoistClient(token)


def find_link(orch, *, source: str | None = None, source_id: str | None = None, todoist_id: str | None = None,
              task_id: str | None = None) -> dict | None:
    st = store(orch)
    if todoist_id:
        return st.by_todoist(str(todoist_id))
    if source and source_id:
        return st.by_source(source, str(source_id))
    if task_id:
        return st.by_task(task_id)
    return None


def _public(link: dict, *, existing: bool, labels: list[str] | None = None) -> dict:
    return {
        "id": link["todoist_id"], "content": link.get("content", ""), "url": task_url(link["todoist_id"]),
        "project_id": link.get("project_id"), "due": link.get("due"), "labels": labels or [],
        "source": link.get("source"), "source_id": link.get("source_id"), "task_id": link.get("task_id"),
        "completed": bool(link.get("completed")), "existing": existing,
    }


def _due_text(due: Any) -> str | None:
    if not due:
        return None
    if isinstance(due, dict):
        return due.get("string") or due.get("datetime") or due.get("date")
    return str(due)


def _due_date(due: Any) -> str | None:
    if isinstance(due, dict):
        d = due.get("date") or due.get("datetime")
        return str(d)[:10] if d else None
    return None


# ---------------------------------------------------------------------------------------------- projects
async def todoist_projects(orch, *, refresh: bool = False) -> list[dict]:
    rt = _rt(orch)
    if refresh or not rt.projects or time.monotonic() - rt.projects_at > PROJECTS_TTL_S:
        rt.projects = await client(orch).projects()
        rt.projects_at = time.monotonic()
    return rt.projects


def _remember_project(orch, proj: dict) -> None:
    rt = _rt(orch)
    if proj and proj.get("id") and all(str(p.get("id")) != str(proj["id"]) for p in rt.projects):
        rt.projects.append(proj)


async def ensure_project(orch, tanayos_project_id: str) -> str | None:
    """Todoist project for a TanayOS project: the user's mapping, else "TanayOS / <Name>" (created if missing)."""
    cfg = orch.project_config(tanayos_project_id) or orch.resolve_project(tanayos_project_id)
    if cfg is None:
        return None
    st = store(orch)
    conf = st.config()
    mapped = (conf.get("project_map") or {}).get(cfg.id)
    if mapped:
        return str(mapped)
    if not conf.get("auto_map_projects", True):
        return None
    async with _rt(orch).lock("projects"):
        conf = st.config()
        mapped = (conf.get("project_map") or {}).get(cfg.id)
        if mapped:
            return str(mapped)
        c = client(orch)
        projects = await todoist_projects(orch)
        ids = {str(p.get("id")) for p in projects}
        root = conf.get("root_project_id")
        if not root or str(root) not in ids:
            found = next((p for p in projects if p.get("name") == ROOT_PROJECT_NAME and not p.get("parent_id")), None)
            if found is None:
                found = await c.create_project(ROOT_PROJECT_NAME)
                _remember_project(orch, found)
            root = str(found["id"])
        child = next((p for p in projects if str(p.get("parent_id") or "") == root and p.get("name") == cfg.name), None)
        if child is None:
            child = await c.create_project(cfg.name, parent_id=root)
            _remember_project(orch, child)
        pid = str(child["id"])
        pmap = dict(st.config().get("project_map") or {})
        pmap[cfg.id] = pid
        st.update_config(project_map=pmap, root_project_id=root)
        return pid


async def resolve_project(orch, project: str | None) -> str | None:
    if not project:
        return None
    if orch.project_config(project) or orch.resolve_project(project):
        return await ensure_project(orch, project)
    try:
        projects = await todoist_projects(orch)
    except TodoistError:
        return None
    low = project.strip().lower()
    for p in projects:
        if str(p.get("id")) == project or str(p.get("name", "")).lower() == low:
            return str(p["id"])
    return None


# ---------------------------------------------------------------------------------------------- public API
async def add_task(orch, content: str, *, description: str = "", project: str | None = None,
                   labels: list[str] | None = None, due_string: str | None = None, due_date: str | None = None,
                   priority: int | None = None, source: str | None = None, source_id: str | None = None,
                   task_id: str | None = None) -> dict:
    """Create a Todoist task (idempotent on (source, source_id)). See the module docstring."""
    st = store(orch)
    source_id = str(source_id) if source_id is not None else None
    if source and source_id:
        found = st.by_source(source, source_id)
        if found:
            return _public(found, existing=True)
    key = f"add:{source}:{source_id}" if source and source_id else f"add:{content}"
    async with _rt(orch).lock(key):
        if source and source_id:
            found = st.by_source(source, source_id)
            if found:
                return _public(found, existing=True)
        c = client(orch)
        conf = st.config()
        all_labels: list[str] = []
        for lb in [conf.get("label") or "tanayos", *(labels or [])]:
            lb = str(lb).strip().replace(" ", "_")
            if lb and lb not in all_labels:
                all_labels.append(lb)
        project_id = await resolve_project(orch, project)
        fields: dict[str, Any] = {
            "content": content.strip()[:500], "description": description or None, "project_id": project_id,
            "labels": all_labels, "due_string": due_string or None, "due_date": None if due_string else due_date,
            "priority": priority if priority in (1, 2, 3, 4) else None,
        }
        try:
            created = await c.create_task(**fields)
        except TodoistAuthError:
            raise
        except TodoistError as exc:
            if exc.status == 400 and due_string:
                log.info("Todoist could not parse due %r; creating without it", due_string)
                fields["due_string"] = None
                fields["description"] = ((description + "\n\n") if description else "") + f"Due: {due_string}"
                created = await c.create_task(**fields)
            else:
                raise
        tid = str(created.get("id") or "")
        if not tid:
            raise TodoistError("Todoist did not return a task id")
        link = st.add_link(todoist_id=tid, source=source, source_id=source_id, task_id=task_id,
                           content=created.get("content") or content, project_id=str(created.get("project_id") or
                                                                                      project_id or "") or None,
                           due=_due_text(created.get("due")) or due_string or due_date)
        return _public(link, existing=False, labels=created.get("labels") or all_labels)


async def _set_tanayos_status(orch, task_id: str | None, done: bool) -> bool:
    if not task_id:
        return False
    task = orch.db.get_task(task_id)
    if task is None:
        return False
    if done and task.status != TaskStatus.DONE:
        await orch.update_task(task, {"status": TaskStatus.DONE})
        return True
    if not done and task.status == TaskStatus.DONE:
        await orch.update_task(task, {"status": TaskStatus.TODO})
        return True
    return False


async def complete_task(orch, todoist_id: str | None = None, *, source: str | None = None,
                        source_id: str | None = None, task_id: str | None = None,
                        update_tanayos: bool = True) -> dict | None:
    """Close a Todoist task (by Todoist id, (source, source_id) or linked TanayOS task id). Idempotent: a task
    already completed is not closed again. Also marks the linked TanayOS task DONE (update_tanayos=True).
    Returns the link dict, or None when there is nothing to complete."""
    st = store(orch)
    link = find_link(orch, todoist_id=todoist_id, source=source, source_id=source_id, task_id=task_id)
    tid = str(todoist_id) if todoist_id else (link or {}).get("todoist_id")
    if not tid:
        return None
    if link and link["completed"]:
        if update_tanayos and st.config().get("complete_two_way", True):
            await _set_tanayos_status(orch, link.get("task_id"), True)
        return _public(link, existing=True)
    async with _rt(orch).lock(f"close:{tid}"):
        try:
            await client(orch).close_task(tid)
        except TodoistError as exc:
            if exc.status != 404:
                raise
            if link:
                st.set_link(tid, deleted=True)
        if link:
            st.set_link(tid, completed=True)
            if update_tanayos:
                await _set_tanayos_status(orch, link.get("task_id"), True)
            link = st.by_todoist(tid) or link
            return _public(link, existing=False)
        return {"id": tid, "url": task_url(tid), "completed": True, "existing": False}


async def reopen_task(orch, todoist_id: str) -> None:
    link = store(orch).by_todoist(todoist_id)
    await client(orch).reopen_task(todoist_id)
    if link:
        store(orch).set_link(todoist_id, completed=False)


# ---------------------------------------------------------------------------------------------- TanayOS → Todoist
_TODOIST_PRIORITY = {1: 3, 2: 1, 3: 1}


def _project_from_conversation(orch, conversation_id: str) -> str | None:
    if conversation_id.startswith("chat-"):
        cfg = orch.project_config(conversation_id[5:])
        return cfg.id if cfg else None
    return None


async def push_tanayos_task(orch, task: Task) -> dict | None:
    if task.status in (TaskStatus.DONE, TaskStatus.FAILED):
        return None
    st = store(orch)
    if st.by_task(task.id) or st.by_source("tanayos", task.id):
        return None
    return await add_task(orch, task.title, description=task.description or "", project=task.project_id,
                          priority=_TODOIST_PRIORITY.get(task.priority), source="tanayos", source_id=task.id,
                          task_id=task.id)


async def on_event(orch, e: Event) -> None:
    """Bus subscriber (registered by start())."""
    if e.type.startswith("task."):
        await _on_task_event(orch, e)
    elif e.type == "ship.updated" and e.project_id:
        await offer_report(orch, e.project_id)


async def _on_task_event(orch, e: Event) -> None:
    if not e.task_id or not is_connected(orch):
        return
    st = store(orch)
    conf = st.config()
    try:
        if e.type == "task.created":
            if conf.get("sync_mode") != "all":
                return
            task = orch.db.get_task(e.task_id)
            if task is not None:
                await push_tanayos_task(orch, task)
            return
        if not conf.get("complete_two_way", True):
            return
        link = st.by_task(e.task_id)
        if link is None or link["deleted"]:
            return
        status = str((e.data or {}).get("status") or "")
        if e.type == "task.completed" or status == TaskStatus.DONE.value:
            if not link["completed"]:
                await complete_task(orch, link["todoist_id"], update_tanayos=False)
        elif link["completed"] and status in (TaskStatus.TODO.value, TaskStatus.IN_PROGRESS.value,
                                              TaskStatus.BLOCKED.value, TaskStatus.WAITING.value):
            await reopen_task(orch, link["todoist_id"])
    except TodoistError as exc:
        log.warning("todoist: could not mirror %s for %s: %s", e.type, e.task_id, exc)


# ---------------------------------------------------------------------------------------------- Todoist → TanayOS
def _checked(item: dict) -> bool:
    return bool(item.get("checked") or item.get("is_completed") or item.get("completed_at"))


async def sync_now(orch) -> dict:
    """One incremental /sync pass: mirror completions of linked Todoist tasks into TanayOS."""
    rt = _rt(orch)
    if rt.sync_lock is None:
        rt.sync_lock = asyncio.Lock()
    st = rt.store
    async with rt.sync_lock:
        if not is_connected(orch):
            return {"ok": False, "detail": "not connected", "changed": 0}
        conf = st.config()
        token = conf.get("sync_token") or "*"
        two_way = conf.get("complete_two_way", True)
        changed = 0
        try:
            c = client(orch)
            try:
                data = await c.sync(token, ["items"])
            except TodoistError as exc:
                if exc.status == 400 and token != "*":  # stale/invalid token: start over with a full sync
                    token = "*"
                    data = await c.sync(token, ["items"])
                else:
                    raise
            items = data.get("items") or []
            seen: set[str] = set()
            for it in items:
                tid = str(it.get("id") or "")
                seen.add(tid)
                link = st.by_todoist(tid)
                if link is None or link["deleted"]:
                    continue
                if it.get("is_deleted"):
                    st.set_link(tid, deleted=True)
                    changed += 1
                    continue
                checked = _checked(it)
                if checked != link["completed"]:
                    st.set_link(tid, completed=checked)
                    changed += 1
                    if two_way:
                        await _set_tanayos_status(orch, link.get("task_id"), checked)
                due = _due_text(it.get("due"))
                if due and due != link.get("due"):
                    st.set_link(tid, due=due)
            if token == "*":
                # a full sync lists only active tasks: settle open links that vanished (completed or deleted)
                for link in [lk for lk in st.links(open_only=True, limit=200) if lk["todoist_id"] not in seen][:25]:
                    t = await c.get_task(link["todoist_id"])
                    if t is None or t.get("is_deleted"):
                        st.set_link(link["todoist_id"], deleted=True)
                        changed += 1
                    elif _checked(t):
                        st.set_link(link["todoist_id"], completed=True)
                        changed += 1
                        if two_way:
                            await _set_tanayos_status(orch, link.get("task_id"), True)
            result = {"at": utcnow(), "ok": True, "detail": f"{len(items)} item(s) checked, {changed} change(s)",
                      "changed": changed, "full": token == "*"}
            st.update_config(sync_token=data.get("sync_token") or token, last_sync=result)
            return result
        except TodoistError as exc:
            result = {"at": utcnow(), "ok": False, "detail": str(exc), "changed": changed}
            upd: dict[str, Any] = {"last_sync": result}
            if isinstance(exc, TodoistAuthError):
                upd["token_check"] = {"at": utcnow(), "ok": False, "detail": str(exc)}
            st.update_config(**upd)
            return result


async def start(orch) -> None:
    unsubscribe = orch.bus.subscribe(lambda e: on_event(orch, e))
    try:
        while True:
            if is_connected(orch):
                try:
                    await sync_now(orch)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("todoist sync crashed")
            await asyncio.sleep(POLL_S)
    finally:
        unsubscribe()


# ---------------------------------------------------------------------------------------------- ship reports
def _report_key(project_id: str, agent_id: str | None, title: str) -> str:
    return f"{project_id}:{agent_id or 'run'}:{hashlib.sha1(title.strip().lower().encode()).hexdigest()[:12]}"


def report_candidates(orch, project_id: str) -> dict | None:
    cfg = orch.project_config(project_id)
    if cfg is None:
        return None
    ship = getattr(orch, "ship", None)
    st_ship = ship.state(cfg.id) if ship is not None else None
    report = getattr(st_ship, "report", None)
    items = []
    st = store(orch)
    for it in (report.not_fixed if report else []):
        if not (it.blocker or "").strip():
            continue
        key = _report_key(cfg.id, st_ship.agent_id, it.title)
        link = st.by_source("ship-report", key)
        items.append({"key": key, "title": it.title, "blocker": it.blocker, "detail": it.detail,
                      "added": link is not None, "url": task_url(link["todoist_id"]) if link else None})
    return {"project_id": cfg.id, "project_name": cfg.name, "agent_id": st_ship.agent_id if st_ship else None,
            "items": items, "pending": sum(1 for i in items if not i["added"])}


async def add_from_report(orch, project_id: str, keys: list[str] | None = None) -> dict:
    cand = report_candidates(orch, project_id)
    if cand is None:
        raise KeyError(project_id)
    created, existing = [], 0
    for it in cand["items"]:
        if keys is not None and it["key"] not in keys:
            continue
        desc = f"Blocker: {it['blocker']}"
        if it["detail"]:
            desc += f"\n{it['detail']}"
        desc += f"\n\nFrom Claude's ship report for {cand['project_name']} (TanayOS)."
        res = await add_task(orch, f"{cand['project_name']}: {it['title']}", description=desc, project=project_id,
                             labels=["blocker"], source="ship-report", source_id=it["key"])
        if res["existing"]:
            existing += 1
        else:
            created.append(res)
    return {"created": created, "existing": existing}


async def offer_report(orch, project_id: str) -> None:
    """On ship.updated: a report with blockers → auto-add (if enabled) or one notification offering it."""
    if not is_connected(orch):
        return
    cand = report_candidates(orch, project_id)
    if not cand or not cand["pending"]:
        return
    st = store(orch)
    conf = st.config()
    offer_key = f"{project_id}:{cand['agent_id'] or 'run'}"
    seen = list(conf.get("offers_seen") or [])
    if offer_key in seen:
        return
    st.update_config(offers_seen=(seen + [offer_key])[-200:])
    if conf.get("auto_from_report"):
        try:
            await add_from_report(orch, project_id)
        except TodoistError as exc:
            log.warning("todoist: auto-add from report failed: %s", exc)
        return
    if conf.get("notify_report_offers", True):
        try:
            from tanayos_core.notify import macos_notify

            n = cand["pending"]
            macos_notify("TanayOS · Todoist", f"{n} blocker{'s' if n != 1 else ''} from {cand['project_name']} — "
                         "add to Todoist?", open_url=f"{WEB_URL}/integrations", group=f"tanayos-todoist-{project_id}")
        except Exception as exc:  # noqa: BLE001
            log.debug("todoist offer notification failed: %r", exc)


def report_offers(orch) -> list[dict]:
    out = []
    for cfg in orch.project_configs():
        try:
            cand = report_candidates(orch, cfg.id)
        except Exception:  # noqa: BLE001
            continue
        if cand and cand["pending"]:
            out.append(cand)
    return out


# ---------------------------------------------------------------------------------------------- reads
async def due_tasks(orch, scope: str = "today") -> list[dict]:
    query = {"today": "today | overdue", "overdue": "overdue", "week": "overdue | 7 days"}.get(scope, "today | overdue")
    tasks = await client(orch).filter_tasks(query)
    today = date.today().isoformat()
    out = []
    for t in tasks:
        d = _due_date(t.get("due"))
        out.append({"id": str(t.get("id")), "content": t.get("content", ""), "due": _due_text(t.get("due")),
                    "due_date": d, "overdue": bool(d and d < today), "priority": t.get("priority", 1),
                    "project_id": t.get("project_id"), "url": task_url(str(t.get("id")))})
    out.sort(key=lambda x: (not x["overdue"], x["due_date"] or "9999", -(x["priority"] or 1)))
    return out


def _fmt_task(t: dict) -> str:
    due = f" — {'**overdue** ' if t['overdue'] else ''}{t['due']}" if t.get("due") else ""
    return f"- [{t['content']}]({t['url']}){due}"


# ---------------------------------------------------------------------------------------------- chat
CONNECT_HINT = ("Todoist isn't connected yet. Open **Integrations → Todoist** and paste your API token "
                "(Todoist Settings → Integrations → Developer).")


def _reply(req, decision, content: str) -> ChatMessage:
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content, route=decision,
                       provider="system")


def _score(query: str, content: str) -> float:
    q = set(re.findall(r"\w+", query.lower())) - {"the", "a", "an", "my", "to", "task"}
    c = set(re.findall(r"\w+", content.lower()))
    if not q:
        return 0.0
    base = len(q & c) / len(q)
    if query.lower() in content.lower():
        base += 0.5
    return base


async def handle_chat(orch, req, decision):
    intent = nlp.parse(getattr(req, "message", "") or "")
    if intent is None:
        return None
    connected = is_connected(orch)
    if intent.kind == "list":
        if not connected:
            return _reply(req, decision, CONNECT_HINT)
        try:
            tasks = await due_tasks(orch, intent.scope)
        except TodoistError as exc:
            return _reply(req, decision, f"Couldn't read Todoist: {exc}")
        label = {"today": "due today or overdue", "overdue": "overdue", "week": "due this week"}[intent.scope]
        if not tasks:
            return _reply(req, decision, f"Nothing {label} in Todoist.")
        lines = [f"**Todoist — {len(tasks)} {label}:**"] + [_fmt_task(t) for t in tasks[:15]]
        if len(tasks) > 15:
            lines.append(f"…and {len(tasks) - 15} more.")
        return _reply(req, decision, "\n".join(lines))

    if intent.kind == "done":
        if not connected:
            return _reply(req, decision, CONNECT_HINT) if intent.explicit else None
        try:
            active = await client(orch).active_tasks()
        except TodoistError as exc:
            return _reply(req, decision, f"Couldn't read Todoist: {exc}") if intent.explicit else None
        ranked = sorted(((_score(intent.query, t.get("content", "")), t) for t in active), key=lambda x: -x[0])
        ranked = [r for r in ranked if r[0] >= 0.6]
        if not ranked:
            if intent.explicit:
                return _reply(req, decision, f"I couldn't find an open Todoist task matching “{intent.query}”.")
            return None
        if len(ranked) > 1 and ranked[1][0] >= ranked[0][0] - 0.1:
            opts = "\n".join(f"- [{t.get('content')}]({task_url(str(t.get('id')))})" for _, t in ranked[:4])
            return _reply(req, decision, f"Which one did you finish?\n{opts}\nSay e.g. “mark <exact name> done”.")
        t = ranked[0][1]
        try:
            await complete_task(orch, str(t.get("id")))
        except TodoistError as exc:
            return _reply(req, decision, f"Couldn't complete it in Todoist: {exc}")
        return _reply(req, decision, f"Done — completed [{t.get('content')}]({task_url(str(t.get('id')))}) in Todoist.")

    # add / remind — explicit and low risk: create immediately
    add = intent.add
    assert add is not None
    add = await nlp.llm_split(orch, add)
    project = None
    if add.project_word:
        cfg = orch.resolve_project(add.project_word)
        project = cfg.id if cfg else add.project_word
    else:
        project = _project_from_conversation(orch, getattr(req, "conversation_id", "") or "")
    conf = store(orch).config()
    tanayos_project = project if project and orch.project_config(project) else None
    task: Task | None = None
    if conf.get("sync_mode") != "off":
        task = Task(title=add.content, project_id=tanayos_project, description="From chat: " + req.message[:300],
                    priority=1 if (add.priority or 0) >= 3 else 2)
    if not connected:
        if task is not None:
            await orch.create_task(task)
            return _reply(req, decision, f"Saved **{add.content}** as a TanayOS task. {CONNECT_HINT}")
        return _reply(req, decision, CONNECT_HINT)
    try:
        res = await add_task(orch, add.content, project=project, due_string=add.due_string, priority=add.priority,
                             source="tanayos" if task else "chat", source_id=task.id if task else None,
                             task_id=task.id if task else None)
    except TodoistError as exc:
        if task is not None:
            await orch.create_task(task)
        return _reply(req, decision, f"Couldn't add it to Todoist ({exc})."
                      + (" Saved it as a TanayOS task instead." if task else ""))
    if task is not None:
        await orch.create_task(task)
    due = f" — due {res['due']}" if res.get("due") else ""
    where = ""
    if project:
        cfg = orch.project_config(project)
        where = f" in TanayOS / {cfg.name}" if cfg else ""
    return _reply(req, decision, f"Added to Todoist{where}: **{res['content']}**{due}.\n[Open in Todoist]({res['url']})")


# ---------------------------------------------------------------------------------------------- briefing / doctor
async def briefing(orch) -> dict | None:
    if not is_connected(orch):
        return None
    try:
        tasks = await due_tasks(orch, "today")
    except TodoistError as exc:
        return {"title": "Todoist: due today / overdue", "lines": [f"Couldn't reach Todoist: {exc}"], "items": [],
                "priority": 40}
    overdue = [t for t in tasks if t["overdue"]]
    today = [t for t in tasks if not t["overdue"]]
    if not tasks:
        lines = ["Nothing due today or overdue."]
    else:
        lines = [f"{len(overdue)} overdue, {len(today)} due today."]
        lines += [f"Overdue: {t['content']} ({t['due']})" for t in overdue[:5]]
        lines += [f"Today: {t['content']}" + (f" ({t['due']})" if t.get("due") and t["due"] != "today" else "")
                  for t in today[:8]]
    return {"title": "Todoist: due today / overdue", "lines": lines, "items": tasks[:20], "priority": 25}


async def check_token(orch, *, force: bool = False) -> dict:
    st = store(orch)
    cached = st.config().get("token_check")
    if not force and cached and cached.get("at"):
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(cached["at"])).total_seconds()
        except ValueError:
            age = TOKEN_CHECK_TTL_S + 1
        if age < TOKEN_CHECK_TTL_S:
            return cached
    try:
        projects = await todoist_projects(orch, refresh=True)
        res = {"at": utcnow(), "ok": True, "detail": f"token valid ({len(projects)} projects)"}
    except TodoistNotConnected as exc:
        return {"at": utcnow(), "ok": False, "detail": str(exc)}
    except TodoistAuthError as exc:
        res = {"at": utcnow(), "ok": False, "detail": str(exc)}
    except TodoistError as exc:
        return {"at": utcnow(), "ok": False, "detail": str(exc), "transient": True}
    st.update_config(token_check=res)
    return res


async def doctor(orch) -> list[dict]:
    if not is_connected(orch):
        return [{"name": "Todoist", "ok": True, "detail": "not connected (optional)",
                 "fix": "Integrations → Todoist: paste your API token to enable reminders and sync."}]
    tok = await check_token(orch)
    out = [{"name": "Todoist token", "ok": bool(tok.get("ok")), "detail": tok.get("detail", ""),
            **({} if tok.get("ok") else {"fix": "Paste a fresh token from Todoist Settings → Integrations → Developer."})}]
    last = store(orch).config().get("last_sync")
    if not last:
        out.append({"name": "Todoist sync", "ok": True, "detail": "not synced yet"})
    else:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(last["at"])).total_seconds()
        except (KeyError, ValueError):
            age = 0
        stale = age > max(POLL_S * 5, 600)
        ok = bool(last.get("ok")) and not stale
        detail = f"last sync {int(age // 60)} min ago: {last.get('detail', '')}"
        out.append({"name": "Todoist sync", "ok": ok, "detail": detail,
                    **({} if ok else {"fix": "Integrations → Todoist → Sync now; check the token."})})
    return out


# ---------------------------------------------------------------------------------------------- REST
router = APIRouter(prefix="/api/integrations/todoist", tags=["todoist"])


def _orch(request: Request):
    return request.app.state.orch


def _http(exc: TodoistError) -> HTTPException:
    if isinstance(exc, TodoistNotConnected):
        return HTTPException(409, str(exc))
    if isinstance(exc, TodoistAuthError):
        return HTTPException(401, str(exc))
    return HTTPException(502, str(exc))


def _status(orch) -> dict:
    st = store(orch)
    conf = st.config()
    token = get_token(orch)
    projects = _rt(orch).projects
    names = {str(p.get("id")): p.get("name") for p in projects}
    root = conf.get("root_project_id")
    pmap = conf.get("project_map") or {}
    mappings = []
    for cfg in orch.project_configs():
        tid = pmap.get(cfg.id)
        name = names.get(str(tid)) if tid else None
        if tid and name and root and any(str(p.get("id")) == str(tid) and str(p.get("parent_id")) == str(root)
                                         for p in projects):
            name = f"{ROOT_PROJECT_NAME} / {name}"
        mappings.append({"project_id": cfg.id, "project_name": cfg.name, "todoist_project_id": tid,
                         "todoist_project_name": name})
    return {
        "connected": bool(token), "token_hint": f"…{token[-4:]}" if token else None,
        "token_check": conf.get("token_check"), "last_sync": conf.get("last_sync"), "poll_seconds": POLL_S,
        "settings": {k: conf.get(k) for k in ("sync_mode", "complete_two_way", "auto_from_report",
                                              "notify_report_offers", "auto_map_projects", "label")},
        "mappings": mappings, "counts": st.counts(),
    }


@router.get("/status")
async def api_status(request: Request):
    return _status(_orch(request))


class TokenBody(BaseModel):
    token: str


@router.put("/token")
async def api_set_token(body: TokenBody, request: Request):
    orch = _orch(request)
    token = body.token.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,80}", token):
        raise HTTPException(400, "That doesn't look like a Todoist API token (40 hex characters).")
    try:
        projects = await TodoistClient(token).projects()
    except TodoistError as exc:
        raise _http(exc) from exc
    set_token(orch, token)
    _rt(orch).projects, _rt(orch).projects_at = projects, time.monotonic()
    store(orch).update_config(token_check={"at": utcnow(), "ok": True,
                                           "detail": f"token valid ({len(projects)} projects)"}, sync_token="*")
    return _status(orch)


@router.delete("/token")
async def api_delete_token(request: Request):
    orch = _orch(request)
    set_token(orch, None)
    store(orch).update_config(token_check=None, last_sync=None, sync_token="*")
    return _status(orch)


@router.post("/test")
async def api_test(request: Request):
    orch = _orch(request)
    if not is_connected(orch):
        raise HTTPException(409, TodoistNotConnected().args[0])
    res = await check_token(orch, force=True)
    out = {"ok": bool(res.get("ok")), "detail": res.get("detail", "")}
    if out["ok"]:
        try:
            out["due_today"] = len(await due_tasks(orch, "today"))
        except TodoistError:
            pass
    return out


@router.get("/projects")
async def api_projects(request: Request, refresh: bool = False):
    try:
        projects = await todoist_projects(_orch(request), refresh=refresh)
    except TodoistError as exc:
        raise _http(exc) from exc
    by_id = {str(p.get("id")): p for p in projects}
    out = []
    for p in projects:
        parent = by_id.get(str(p.get("parent_id") or ""))
        out.append({"id": str(p.get("id")), "name": p.get("name"), "parent_id": p.get("parent_id"),
                    "path": f"{parent.get('name')} / {p.get('name')}" if parent else p.get("name"),
                    "inbox": bool(p.get("inbox_project") or p.get("is_inbox_project"))})
    return out


class SettingsBody(BaseModel):
    sync_mode: str | None = None
    complete_two_way: bool | None = None
    auto_from_report: bool | None = None
    notify_report_offers: bool | None = None
    auto_map_projects: bool | None = None
    label: str | None = None


@router.put("/settings")
async def api_settings(body: SettingsBody, request: Request):
    orch = _orch(request)
    changes = body.model_dump(exclude_none=True)
    if "sync_mode" in changes and changes["sync_mode"] not in SYNC_MODES:
        raise HTTPException(400, f"sync_mode must be one of {SYNC_MODES}")
    if "label" in changes:
        changes["label"] = re.sub(r"\s+", "_", changes["label"].strip()) or "tanayos"
    store(orch).update_config(**changes)
    return _status(orch)


class MappingBody(BaseModel):
    project_id: str
    todoist_project_id: str | None = None  # None → unmapped (auto-create on next use if enabled)


@router.put("/mapping")
async def api_mapping(body: MappingBody, request: Request):
    orch = _orch(request)
    if orch.project_config(body.project_id) is None:
        raise HTTPException(404, f"unknown project {body.project_id}")
    st = store(orch)
    pmap = dict(st.config().get("project_map") or {})
    if body.todoist_project_id:
        pmap[body.project_id] = body.todoist_project_id
    else:
        pmap.pop(body.project_id, None)
    st.update_config(project_map=pmap)
    return _status(orch)


@router.post("/mapping/{project_id}/auto")
async def api_mapping_auto(project_id: str, request: Request):
    orch = _orch(request)
    if orch.project_config(project_id) is None:
        raise HTTPException(404, f"unknown project {project_id}")
    st = store(orch)
    pmap = dict(st.config().get("project_map") or {})
    pmap.pop(project_id, None)
    st.update_config(project_map=pmap)
    prev = st.config().get("auto_map_projects", True)
    st.update_config(auto_map_projects=True)
    try:
        await ensure_project(orch, project_id)
    except TodoistError as exc:
        raise _http(exc) from exc
    finally:
        st.update_config(auto_map_projects=prev)
    return _status(orch)


@router.post("/sync")
async def api_sync(request: Request):
    orch = _orch(request)
    if not is_connected(orch):
        raise HTTPException(409, TodoistNotConnected().args[0])
    return await sync_now(orch)


class AddBody(BaseModel):
    content: str
    description: str = ""
    project: str | None = None
    labels: list[str] | None = None
    due_string: str | None = None
    due_date: str | None = None
    priority: int | None = None
    source: str | None = None
    source_id: str | None = None


@router.post("/tasks")
async def api_add_task(body: AddBody, request: Request):
    try:
        return await add_task(_orch(request), **body.model_dump())
    except TodoistError as exc:
        raise _http(exc) from exc


@router.get("/report-offers")
async def api_report_offers(request: Request):
    return report_offers(_orch(request))


@router.get("/from-report/{project_id}")
async def api_report_preview(project_id: str, request: Request):
    cand = report_candidates(_orch(request), project_id)
    if cand is None:
        raise HTTPException(404, f"unknown project {project_id}")
    return cand


class FromReportBody(BaseModel):
    keys: list[str] | None = None  # subset of report-item keys; None → every pending blocker


@router.post("/from-report/{project_id}")
async def api_from_report(project_id: str, request: Request, body: FromReportBody | None = None):
    orch = _orch(request)
    try:
        res = await add_from_report(orch, project_id, (body.keys if body else None))
    except KeyError as exc:
        raise HTTPException(404, f"unknown project {project_id}") from exc
    except TodoistError as exc:
        raise _http(exc) from exc
    return {**res, "report": report_candidates(orch, project_id)}
