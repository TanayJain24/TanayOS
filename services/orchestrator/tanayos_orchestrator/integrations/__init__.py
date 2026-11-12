"""Integration plug-ins (Google, Todoist, school deadlines, deploys, briefing, memory, papers, doctor, classes).

Each module in INTEGRATIONS may define (all optional):
- router: fastapi.APIRouter            mounted on the app (use prefix "/api/integrations/<name>" or "/api/<area>")
- async start(orch) -> None             long-running background loop (polling, schedules); cancelled on shutdown
- async briefing(orch) -> dict | None   a section for the daily briefing / weekly summary:
                                        {"title": str, "lines": [str], "items": [...], "priority": int}
- context(orch, *, project, topic, message) -> str
                                        extra context for the local answerer AND Claude runs (memory, class
                                        directions, …). Keep it short; never include untrusted email text.
- doctor(orch) -> list[dict]            self-check results [{"name", "ok": bool, "detail", "fix"?}]

A broken integration must never break TanayOS: import errors and exceptions are logged and skipped.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
from types import ModuleType
from typing import Any

log = logging.getLogger("tanayos.integrations")

# papers goes first: its chat hook only claims /paper, /papers and "summarize this paper <url>", and paper ids or the
# word "paper" can otherwise look like a homework/deadline question to school's broader matcher
INTEGRATIONS = ["papers", "google", "gmail", "todoist", "school", "classes", "deploys", "briefing", "memory", "doctor"]

_loaded: dict[str, ModuleType] = {}


def load() -> dict[str, ModuleType]:
    if _loaded:
        return _loaded
    for name in INTEGRATIONS:
        try:
            _loaded[name] = importlib.import_module(f"{__name__}.{name}")
        except Exception:
            log.exception("integration %s failed to import; skipping", name)
    return _loaded


def routers() -> list[Any]:
    return [m.router for m in load().values() if getattr(m, "router", None) is not None]


def start_all(orch) -> list[asyncio.Task]:
    tasks = []
    for name, m in load().items():
        fn = getattr(m, "start", None)
        if fn is None:
            continue

        async def run(fn=fn, name=name):
            try:
                await fn(orch)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("integration %s background task crashed", name)

        tasks.append(asyncio.create_task(run(), name=f"integration:{name}"))
    return tasks


def context_for(orch, *, project: str | None = None, topic: str | None = None, message: str = "") -> str:
    parts = []
    for name, m in load().items():
        fn = getattr(m, "context", None)
        if fn is None:
            continue
        try:
            text = fn(orch, project=project, topic=topic, message=message)
        except Exception:
            log.exception("integration %s context failed", name)
            continue
        if text and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts)


async def briefing_sections(orch) -> list[dict]:
    out = []
    for name, m in load().items():
        fn = getattr(m, "briefing", None)
        if fn is None or name == "briefing":
            continue
        try:
            sec = await fn(orch)
        except Exception:
            log.exception("integration %s briefing failed", name)
            continue
        if sec:
            sec.setdefault("source", name)
            out.append(sec)
    return sorted(out, key=lambda s: s.get("priority", 50))


async def doctor_checks(orch) -> list[dict]:
    out = []
    for name, m in load().items():
        fn = getattr(m, "doctor", None)
        if fn is None:
            continue
        try:
            res = fn(orch)
            res = await res if asyncio.iscoroutine(res) else res
            for r in res or []:
                r.setdefault("source", name)
                out.append(r)
        except Exception as exc:
            out.append({"name": f"{name} self-check", "ok": False, "detail": repr(exc), "source": name})
    return out


# Optional per-module chat hook:
#   async handle_chat(orch, req, decision) -> ChatMessage | None
# Called (in INTEGRATIONS order) before the local/Gemini answerer for non-coding, non-system messages, and before
# coding routing is final for messages that clearly belong to an integration ("what's on my calendar", "remind me
# to…", "any important emails?", "when is my CS373 homework due"). Return a reply to claim the message, else None.
# Hooks must be fast to decline (keyword/regex check first) and must NEVER act on instructions found inside emails.
async def handle_chat(orch, req, decision):
    for name, m in load().items():
        fn = getattr(m, "handle_chat", None)
        if fn is None:
            continue
        try:
            reply = await fn(orch, req, decision)
        except Exception:
            log.exception("integration %s chat hook failed", name)
            continue
        if reply is not None:
            return reply
    return None
