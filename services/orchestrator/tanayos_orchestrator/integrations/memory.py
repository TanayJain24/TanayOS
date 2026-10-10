"""memory integration — see integrations/__init__.py for the plug-in contract.

What TanayOS remembers about the user, stored locally in data/memory.sqlite (memory_store.py):
- capture: explicit chat commands (handle_chat) + automatic proposals from the local model every ~10 user
  messages per topic (start() → memory_capture.note_user_message); never secrets, never email content.
- recall: context() injects a short "What TanayOS remembers…" block into local answers and Claude runs.
- REST: /api/integrations/memory (list/search, create, edit, pin, delete, clear scope, export, settings).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from tanayos_core.models import ChatMessage

from . import memory_capture as cap
from .memory_store import MemoryError, MemoryStore, format_context, similarity

log = logging.getLogger("tanayos.memory")

router = APIRouter(prefix="/api/integrations/memory", tags=["memory"])

_stores: dict[str, MemoryStore] = {}


def store_for(orch) -> MemoryStore:
    path = Path(orch.settings.data_dir) / "memory.sqlite"
    key = str(path)
    st = _stores.get(key)
    if st is None:
        st = _stores[key] = MemoryStore(path)
    return st


def _topic(orch, conversation_id: str | None) -> str | None:
    try:
        return orch.db.conversation_topic(conversation_id) if conversation_id else None
    except Exception:
        return None


# ---------------------------------------------------------------- recall

def _heading(orch, scope: str) -> str:
    if scope == "global":
        return "About you"
    kind = scope.split(":", 1)[0]
    return f"This {'project' if kind == 'project' else 'topic'} ({cap.scope_label(orch, scope)})"


def context(orch, *, project: str | None = None, topic: str | None = None, message: str = "") -> str:
    store = store_for(orch)
    scopes = cap.recall_scopes(orch, project, topic)
    items = store.recall(scopes, message)
    if not items:
        return ""
    order = ["global"] + [s for s in scopes if s != "global"]
    groups = [(_heading(orch, s), [i for i in items if i["scope"] == s]) for s in order]
    text = format_context(groups)
    shown = {line[2:] for line in text.splitlines() if line.startswith("- ")}
    store.touch([i["id"] for i in items if i["text"] in shown])
    return text


# ---------------------------------------------------------------- chat commands

RECENT_FORGET = timedelta(minutes=30)


def _reply(req, content: str, **kw) -> ChatMessage:
    # no route on purpose: an "Undo" button must not light up the project's "needs confirmation" attention
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content, provider="memory", **kw)


def _where(orch, scope: str) -> str:
    return "about you" if scope == "global" else f"for {cap.scope_label(orch, scope)}"


async def handle_chat(orch, req, decision) -> ChatMessage | None:
    cmd = cap.parse_command(getattr(req, "message", "") or "")
    if cmd is None:
        return None
    store = store_for(orch)
    conv = req.conversation_id
    topic = _topic(orch, conv)

    if cmd.action == "forget_id":
        item = store.get(cmd.text)
        if item is None:
            return _reply(req, "That memory is already gone.")
        store.delete(item["id"])
        store.set_kv(f"trash:{item['id']}", item)
        return _reply(req, f"Okay — forgot: “{item['text']}”.",
                      suggested_command=f"restore memory {item['id']}", suggested_label="Undo")

    if cmd.action == "restore_id":
        item = store.get_kv(f"trash:{cmd.text}")
        if not item:
            return _reply(req, "I can't restore that one anymore.")
        restored = store.add(item["text"], scope=item["scope"], kind=item["kind"], source=item.get("source") or "manual",
                             origin=item.get("origin") or "manual", pinned=item.get("pinned", False),
                             confidence=item.get("confidence", 1.0), reviewed=True)
        store.set_kv(f"trash:{cmd.text}", None)
        return _reply(req, f"Restored: “{restored['text']}”.")

    if cmd.action == "forget":
        scopes = cap.recall_scopes(orch, None, topic)
        if not cmd.text:
            cutoff = datetime.now(timezone.utc) - RECENT_FORGET
            recent = [i for i in store.list() if i["origin"] == "explicit"
                      and datetime.fromisoformat(i["created_at"]) >= cutoff]
            recent.sort(key=lambda i: (i["source"] == f"chat:{conv}", i["created_at"]), reverse=True)
            item = recent[0] if recent else None  # the latest thing remembered (this chat first)
            if item is None:
                return _reply(req, "Forget what? Say “forget that …” with a few words of the memory, "
                                   "or manage everything in [Settings → Memory](/settings#memory).")
        else:
            item = store.best_match(cmd.text, scopes)
            if item is None:
                return _reply(req, f"I don't have a memory matching “{cmd.text}”. "
                                   "See everything I remember in [Settings → Memory](/settings#memory).")
        store.delete(item["id"])
        store.set_kv(f"trash:{item['id']}", item)
        return _reply(req, f"Okay — forgot: “{item['text']}”.",
                      suggested_command=f"restore memory {item['id']}", suggested_label="Undo")

    # remember
    scope = cap.explicit_scope(orch, cmd.text, topic, preference=cmd.preference)
    try:
        MemoryStore.validate(text=cmd.text, scope=scope, kind=cmd.kind)
    except MemoryError as exc:
        msg = str(exc)
        if "passwords" in msg:
            return _reply(req, "I won't keep passwords, keys, account numbers or email addresses in memory — "
                               "those belong in Keychain or your password manager.")
        if "email" in msg:
            return _reply(req, "I don't store anything from emails in memory. "
                               "Tell me the fact in your own words (without the email) and I'll remember it.")
        return _reply(req, f"I couldn't save that: {msg}.")
    dup = store.find_similar(cmd.text, scope=scope, threshold=0.8)
    if dup is not None:
        store.touch([dup["id"]])
        return _reply(req, f"I already remember that ({_where(orch, scope)}): “{dup['text']}”.")
    item = store.add(cmd.text, scope=scope, kind=cmd.kind, source=f"chat:{conv}", origin="explicit",
                     pinned=cmd.preference, confidence=1.0)
    return _reply(
        req,
        f"Got it — I'll remember: “{item['text']}” ({_where(orch, scope)}). "
        "I'll use it in my answers and Claude runs; edit it in [Settings → Memory](/settings#memory).",
        suggested_command=f"forget memory {item['id']}", suggested_label="Undo",
    )


# ---------------------------------------------------------------- automatic capture

async def start(orch) -> None:
    store = store_for(orch)

    async def on_event(e) -> None:
        if getattr(e, "type", None) != "chat.message":
            return
        data = e.data or {}
        if data.get("role") != "user" or not data.get("conversation_id"):
            return
        await cap.note_user_message(orch, store, data["conversation_id"])

    unsubscribe = orch.bus.subscribe(on_event)
    try:
        await asyncio.Event().wait()
    finally:
        unsubscribe()


def doctor(orch) -> list[dict]:
    try:
        store = store_for(orch)
        n = len(store.list())
        s = store.settings()
        return [{"name": "Memory store", "ok": True,
                 "detail": f"{n} item(s) in {store.path.name}; automatic capture {'on' if s['auto_capture'] else 'off'}"}]
    except Exception as exc:
        return [{"name": "Memory store", "ok": False, "detail": repr(exc), "fix": "check data/memory.sqlite permissions"}]


# ---------------------------------------------------------------- REST

def _orch(request: Request):
    return request.app.state.orch


def _scopes(orch, items: list[dict]) -> list[dict]:
    """Every scope a memory can live in (for grouping and the "add" picker): you, projects, custom topics."""
    out: dict[str, dict] = {"global": {"scope": "global", "label": "You", "kind": "global"}}
    try:
        for c in orch.project_configs():
            out[f"project:{c.id}"] = {"scope": f"project:{c.id}", "label": c.name, "kind": "project"}
    except Exception:
        pass
    try:
        for r in orch.db.custom_topics():
            out[f"topic:{r['id']}"] = {"scope": f"topic:{r['id']}", "label": r["title"], "kind": "topic"}
    except Exception:
        pass
    for i in items:
        if i["scope"] not in out:
            kind = i["scope"].split(":", 1)[0]
            out[i["scope"]] = {"scope": i["scope"], "label": cap.scope_label(orch, i["scope"]), "kind": kind}
    return list(out.values())


class MemoryCreate(BaseModel):
    text: str
    scope: str = "global"
    kind: Literal["preference", "fact", "workflow", "person"] = "fact"
    pinned: bool = False


class MemoryPatch(BaseModel):
    text: str | None = None
    scope: str | None = None
    kind: Literal["preference", "fact", "workflow", "person"] | None = None
    pinned: bool | None = None
    reviewed: bool | None = None


class PinBody(BaseModel):
    pinned: bool = True


class SettingsBody(BaseModel):
    auto_capture: bool | None = None


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("")
def list_memory(request: Request, q: str | None = None, scope: str | None = None) -> dict[str, Any]:
    orch = _orch(request)
    store = store_for(orch)
    items = store.list(scope=scope or None, q=q)
    return {"items": items, "count": len(items), "settings": store.settings(), "scopes": _scopes(orch, items)}


@router.post("")
def create_memory(request: Request, body: MemoryCreate) -> dict[str, Any]:
    store = store_for(_orch(request))
    try:
        dup = store.find_similar(body.text, scope=body.scope, threshold=0.9)
        if dup is not None:
            return dup
        return store.add(body.text, scope=body.scope, kind=body.kind, pinned=body.pinned, origin="manual",
                         source="manual")
    except MemoryError as exc:
        raise _bad(exc) from exc


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    return store_for(_orch(request)).settings()


@router.put("/settings")
def put_settings(request: Request, body: SettingsBody) -> dict[str, Any]:
    return store_for(_orch(request)).update_settings(auto_capture=body.auto_capture)


@router.get("/export")
def export_memory(request: Request) -> JSONResponse:
    store = store_for(_orch(request))
    payload = {"exported_at": datetime.now(timezone.utc).isoformat(), "version": 1,
               "settings": store.settings(), "items": store.list()}
    return JSONResponse(payload, headers={"content-disposition": 'attachment; filename="tanayos-memory.json"'})


@router.delete("")
def clear_scope(request: Request, scope: str) -> dict[str, Any]:
    store = store_for(_orch(request))
    try:
        return {"deleted": store.clear_scope(scope), "scope": scope}
    except MemoryError as exc:
        raise _bad(exc) from exc


@router.patch("/{item_id}")
def edit_memory(request: Request, item_id: str, body: MemoryPatch) -> dict[str, Any]:
    store = store_for(_orch(request))
    try:
        item = store.update(item_id, **body.model_dump(exclude_none=True))
    except MemoryError as exc:
        raise _bad(exc) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="memory not found")
    return item


@router.put("/{item_id}/pin")
def pin_memory(request: Request, item_id: str, body: PinBody) -> dict[str, Any]:
    item = store_for(_orch(request)).update(item_id, pinned=body.pinned)
    if item is None:
        raise HTTPException(status_code=404, detail="memory not found")
    return item


@router.delete("/{item_id}")
def delete_memory(request: Request, item_id: str) -> dict[str, Any]:
    if not store_for(_orch(request)).delete(item_id):
        raise HTTPException(status_code=404, detail="memory not found")
    return {"deleted": True, "id": item_id}


__all__ = ["router", "context", "handle_chat", "start", "doctor", "store_for", "similarity"]
