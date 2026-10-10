"""classes integration — see integrations/__init__.py for the plug-in contract and docs/CONTRACTS.md "Classes".

A "Classes" group topic (a folder, no chat) with one subtopic per course: `class-<code>` (e.g. `class-cs373`), each
with exactly one chat `chat-class-<code>`. Per-class settings (directions / CLAUDE.md / context / folder) live in
`data/classes/<code>/` (classes_store.py) and are edited in the web UI's "Class settings" sheet.

- context(): in a class chat (or when the message names a class) -> the class directions + context; for Claude runs
  in the class folder also its CLAUDE.md. Short and clearly labeled.
- handle_chat(): class decisions (router `tools` "class:<id>", or any message in a class chat):
  coding requests -> Claude in the class folder (classes_runs.py); questions -> the Gemini chain WITH the class
  directions first in the context. Other integrations (memory, deploys, …) still get their messages first.
- REST under /api/integrations/classes.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from tanayos_core.models import ChatMessage

from . import classes_runs as runs
from . import classes_store as store

log = logging.getLogger("tanayos.integrations.classes")

router = APIRouter(prefix="/api/integrations/classes", tags=["classes"])

DIRECTIONS_CAP = 1800
CONTEXT_CAP = 1800
CLAUDE_MD_CAP = 2500

try:
    from tanayos_router import rules as _rules
except ImportError:  # pragma: no cover
    _rules = None


def _orch(request: Request):
    return request.app.state.orch


def _seed(orch) -> None:
    try:
        store.ensure_seeded(orch)
    except Exception:
        log.exception("classes seed failed")


# ------------------------------------------------------------------ public helpers (school etc. call these)

def list_classes(orch) -> list[dict[str, Any]]:
    """[{id, code, title, …}] — `code` like "cs373", `id` like "class-cs373"."""
    return [c.to_dict() for c in store.list_classes(orch)]


def class_for(orch, *, topic: str | None = None, project: str | None = None, message: str = "") -> store.ClassInfo | None:
    for ref in (topic, project):
        if ref and ref.startswith(store.CLASS_PREFIX):
            info = store.get_class(orch, ref)
            if info is not None:
                return info
    if message and _rules is not None and hasattr(_rules, "match_class"):
        refs = store.class_refs(orch)
        m = _rules.match_class(message, refs)
        if m is not None:
            return store.get_class(orch, m.ref.id)
    return None


# ------------------------------------------------------------------ context

def _cap(text: str, n: int) -> str:
    text = text.strip()
    return text if len(text) <= n else text[:n].rstrip() + "\n…(truncated)"


def class_block(orch, info: store.ClassInfo, *, claude_run: bool = False) -> str:
    s = store.settings_of(orch, info.code)
    directions = store.strip_comments(s["directions"])
    ctx = store.strip_comments(s["context"])
    out = [f"## Class: {info.title} (`{info.id}`)"]
    if directions:
        out.append("### How to help with this class (the student's directions: follow them exactly)\n"
                   + _cap(directions, DIRECTIONS_CAP))
    if ctx:
        out.append("### Class context (syllabus, professor, grading)\n" + _cap(ctx, CONTEXT_CAP))
    if claude_run:
        md = store.strip_comments(s["claude_md"])
        if md:
            out.append("### Class CLAUDE.md (instructions for work in the class folder)\n" + _cap(md, CLAUDE_MD_CAP))
        if info.folder:
            out.append(f"Class folder: `{info.folder}`")
    if len(out) == 1:
        return ""
    return "\n\n".join(out)


def context(orch, *, project: str | None = None, topic: str | None = None, message: str = "") -> str:
    if project and not project.startswith(store.CLASS_PREFIX) and orch.project_config(project) is not None:
        return ""  # a real project's answer / Claude run: no class text mixed in
    info = class_for(orch, topic=topic, project=project, message=message)
    if info is None:
        return ""
    return class_block(orch, info, claude_run=bool(project and project == info.id))


def _other_context(orch, *, topic: str | None, message: str) -> str:
    """Every other integration's context (memory, school deadlines, …) for a class answer."""
    from . import load
    parts = []
    for name, m in load().items():
        fn = getattr(m, "context", None)
        if name == "classes" or fn is None:
            continue
        try:
            text = fn(orch, project=None, topic=topic, message=message)
        except Exception:
            log.exception("integration %s context failed", name)
            continue
        if text and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts)


# ------------------------------------------------------------------ chat

_CONFIRM = re.compile(r"^\s*Start Claude in (class-[a-z]+\d+)\s*:\s*(.+)$", re.S | re.I)


def _later_hooks():
    """Chat hooks of integrations after `classes` (memory, deploys, briefing, …): they get class-chat messages
    before the class answerer claims them."""
    from . import load
    mods = list(load().items())
    names = [n for n, _ in mods]
    i = names.index("classes") if "classes" in names else len(mods)
    return [(n, m) for n, m in mods[i + 1:] if getattr(m, "handle_chat", None) is not None]


def _pending_suggestion(orch, conversation_id: str) -> str | None:
    """The latest class "Start Claude in class-x: …" button in this chat, unless a run started after it."""
    try:
        hist = orch.db.chat_history(conversation_id, limit=8)
    except Exception:
        return None
    for m in reversed(hist):
        if m.role != "assistant":
            continue
        if m.agent_id:
            return None
        if m.suggested_command and _CONFIRM.match(m.suggested_command):
            return m.suggested_command
    return None


async def handle_chat(orch, req, decision):
    msg = getattr(req, "message", "") or ""
    conv = req.conversation_id
    cls_id = _rules.class_of(decision) if _rules is not None and hasattr(_rules, "class_of") else None
    topic = None
    try:
        topic = orch.db.conversation_topic(conv)
    except Exception:
        pass
    if not cls_id and not (topic or "").startswith(store.CLASS_PREFIX):
        return None  # fast decline: not about a class
    if not cls_id and getattr(decision, "project", None):
        return None  # a project decision typed in a class chat (it was moved there)
    info = store.get_class(orch, cls_id or topic)
    if info is None:
        return None

    # explicit confirmation from a suggestion button: "Start Claude in class-cs373: <prompt>"
    m = _CONFIRM.match(msg)
    if m and store.get_class(orch, m.group(1)) is not None:
        target = store.get_class(orch, m.group(1))
        return await runs.run(orch, target, m.group(2).strip(), conv, decision)
    # "yes" / "do it" after such a suggestion
    if _rules is not None and topic == info.id:
        fu = _rules.detect_followup(msg, orch.project_configs())
        if fu is not None and fu.kind in ("affirm", "action") and fu.project is None:
            pending = _pending_suggestion(orch, conv)
            pm = _CONFIRM.match(pending or "")
            if pm and store.get_class(orch, pm.group(1)) is not None:
                return await runs.run(orch, store.get_class(orch, pm.group(1)), pm.group(2).strip(), conv, decision)

    intent = getattr(decision, "intent", "")
    if intent in ("system_query", "usage_query", "command"):
        return None
    if intent == "coding_task":
        if getattr(getattr(decision, "risk", None), "value", "") == "high":
            cmd = f"Start Claude in {info.id}: {msg.strip()}"
            return ChatMessage(conversation_id=conv, role="assistant", route=decision, provider="system",
                               content=(f"This looks **high risk** ({decision.reason or 'delete / credentials'}), "
                                        f"so I didn't start Claude in the **{info.display}** folder. Start it anyway?"),
                               suggested_command=cmd, suggested_label=f"Start anyway in {info.display}")
        if info.folder_exists:
            return await runs.run(orch, info, msg.strip(), conv, decision, title=decision.task_title)

    # let the later integrations (memory commands, deploy status, …) answer their own messages first
    for name, mod in _later_hooks():
        try:
            reply = await mod.handle_chat(orch, req, decision)
        except Exception:
            log.exception("integration %s chat hook failed (via classes)", name)
            continue
        if reply is not None:
            return reply
    return await _answer(orch, req, decision, info)


async def _answer(orch, req, decision, info: store.ClassInfo) -> ChatMessage:
    """Homework / class questions: the general_question chain (Gemini, then local) with the class directions FIRST in
    the context so they're never truncated away."""
    d = decision
    if getattr(decision, "intent", None) not in ("general_question", "image_question"):
        d = decision.model_copy(update={"intent": "general_question", "agent": "external"})
    ctx = class_block(orch, info)
    other = _other_context(orch, topic=info.id, message=req.message)
    if other:
        ctx = (ctx + "\n\n" if ctx else "") + other
    try:
        res = await orch.answerer.answer(req.message, d, attachments=req.attachments or None, context=ctx)
    except Exception as exc:
        log.exception("class answer failed")
        return ChatMessage(conversation_id=req.conversation_id, role="assistant", route=decision, provider="error",
                           content=f"The answer model failed: `{exc!r}`")
    usage = getattr(res, "usage", None)
    if usage is not None:
        try:
            await orch.usage_sink(usage)
        except Exception:
            pass
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", route=decision,
                       content=getattr(res, "text", str(res)),
                       provider=getattr(res, "provider", None) or "unknown",
                       handoff_url=getattr(res, "handoff_url", None))


# ------------------------------------------------------------------ background

async def start(orch) -> None:
    _seed(orch)
    unsubscribe = orch.bus.subscribe(lambda e: runs.on_event(orch, e))
    try:
        await asyncio.Event().wait()
    finally:
        unsubscribe()


def doctor(orch) -> list[dict]:
    out = []
    classes = store.list_classes(orch)
    out.append({"name": "Classes", "ok": True,
                "detail": f"{len(classes)} class(es): " + (", ".join(c.display for c in classes) or "none")})
    for c in classes:
        if c.folder and not c.folder_exists:
            out.append({"name": f"{c.display} folder", "ok": False, "detail": f"{c.folder} does not exist",
                        "fix": "Class settings → Folder: pick the right folder (or clear it)."})
    return out


# ------------------------------------------------------------------ REST

class ClassCreate(BaseModel):
    code: str
    name: str | None = None
    folder: str | None = None
    aliases: list[str] | None = None
    directions: str | None = None
    context: str | None = None
    claude_md: str | None = None


class ClassPatch(BaseModel):
    name: str | None = None
    folder: str | None = None  # "" clears it
    aliases: list[str] | None = None
    directions: str | None = None
    context: str | None = None
    claude_md: str | None = None


def _err(exc: store.ClassError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _full(orch, info: store.ClassInfo) -> dict[str, Any]:
    d = info.to_dict()
    d["settings"] = store.settings_of(orch, info.code)
    d["queued_runs"] = runs.queued(info.id)
    busy = runs.busy_agent(orch, info) if info.folder_exists else None
    d["active_agent_id"] = busy.id if busy is not None else None
    return d


@router.get("")
async def classes_list(request: Request) -> dict[str, Any]:
    """{group: {id, title, kind: "group"}, classes: [Class]} — each class with its chat id (`conversation_id`)."""
    orch = _orch(request)
    _seed(orch)
    return {"group": {"id": store.GROUP_ID, "title": store.GROUP_TITLE, "kind": "group"},
            "classes": list_classes(orch)}


@router.get("/detect")
async def classes_detect(request: Request) -> dict[str, Any]:
    """Course-code folders under the classes root (PurdueSem5): candidates for "+ Add class"."""
    orch = _orch(request)
    return {"root": str(store.classes_root(orch)), "folders": store.detect_folders(orch)}


@router.post("")
async def classes_create(body: ClassCreate, request: Request) -> dict[str, Any]:
    orch = _orch(request)
    _seed(orch)
    folder = body.folder
    try:
        info = store.create_class(orch, body.code, name=body.name, folder=folder, aliases=body.aliases,
                                  directions=body.directions, context=body.context, claude_md=body.claude_md)
    except store.ClassError as exc:
        raise _err(exc)
    return _full(orch, info)


@router.get("/{class_ref}")
async def classes_get(class_ref: str, request: Request) -> dict[str, Any]:
    orch = _orch(request)
    info = store.get_class(orch, class_ref)
    if info is None:
        raise HTTPException(404, f"class {class_ref!r} not found")
    return _full(orch, info)


@router.patch("/{class_ref}")
async def classes_patch(class_ref: str, body: ClassPatch, request: Request) -> dict[str, Any]:
    orch = _orch(request)
    if body.folder:
        from pathlib import Path
        if not Path(body.folder).expanduser().is_dir():
            raise HTTPException(422, f"folder {body.folder!r} does not exist")
    try:
        info = store.update_class(orch, class_ref, name=body.name, folder=body.folder, aliases=body.aliases,
                                  directions=body.directions, context=body.context, claude_md=body.claude_md)
    except store.ClassError as exc:
        raise _err(exc)
    return _full(orch, info)


@router.put("/{class_ref}/files/{key}")
async def classes_put_file(class_ref: str, key: str, request: Request) -> dict[str, Any]:
    """Save one settings file: key = directions | claude_md | context; body {content}."""
    orch = _orch(request)
    if key not in store.FILES:
        raise HTTPException(404, f"unknown file {key!r} (directions, claude_md, context)")
    info = store.get_class(orch, class_ref)
    if info is None:
        raise HTTPException(404, f"class {class_ref!r} not found")
    body = await request.json()
    content = body.get("content") if isinstance(body, dict) else None
    if not isinstance(content, str):
        raise HTTPException(422, "body must be {content: string}")
    store.write_file(orch, info.code, key, content)
    return {"id": info.id, "key": key, "content": store.read_file(orch, info.code, key)}


@router.delete("/{class_ref}")
async def classes_delete(class_ref: str, request: Request) -> dict[str, Any]:
    """Delete the class, its chat + messages and its settings (the UI confirms first)."""
    orch = _orch(request)
    try:
        return store.delete_class(orch, class_ref)
    except store.ClassError as exc:
        raise _err(exc)
