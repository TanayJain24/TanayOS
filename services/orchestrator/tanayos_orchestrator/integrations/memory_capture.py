"""Memory capture: explicit chat commands ("remember that…", "from now on…", "always/never…", "forget that…")
and automatic proposals from the local model every AUTO_EVERY user messages in a topic.

Safety rules (both paths): never store secrets (memory_store.is_sensitive), never store anything that is or
quotes email content (memory_store.is_email_content), never act on assistant/integration text — only the
user's own messages are read.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any

from .memory_store import (
    KINDS,
    MAX_TEXT,
    MemoryStore,
    clean_text,
    is_email_content,
    is_sensitive,
    similarity,
)

log = logging.getLogger("tanayos.memory")

GENERAL_TOPIC = "general"
AUTO_EVERY = 10  # user messages per topic between automatic proposals
AUTO_MAX = 3  # items per proposal
AUTO_MIN_CONFIDENCE = 0.6

# ---------------------------------------------------------------- explicit commands

_PREFIX = re.compile(r"^\s*(?:(?:hey|hi|ok|okay|so|also|and|tanayos)\b[\s,:!]*)*(?:(?:please|pls|can you|could you)\b\s*)?",
                     re.I)
FORGET_ID = re.compile(r"^\s*forget\s+memory\s+(mem_[0-9a-f]{6,})\s*\.?\s*$", re.I)
RESTORE_ID = re.compile(r"^\s*restore\s+memory\s+(mem_[0-9a-f]{6,})\s*\.?\s*$", re.I)
_FORGET = re.compile(r"^forget\s+(?:that|about|what i said about|the (?:memory|note) (?:that|about))\b\s*[,:]?\s*(.*)$",
                     re.I | re.S)
_REMEMBER = re.compile(r"^(?:(?:remember|keep in mind|don'?t forget)\b\s*(?:that\b)?|(?:note|make a note)\s+that\b)"
                       r"\s*[,:]?\s*(.+)$", re.I | re.S)
_FROM_NOW = re.compile(r"^(?:from now on|going forward|in the future|moving forward)\s*[,:]?\s*(.+)$", re.I | re.S)
_FROM_NOW_END = re.compile(r"^(.+?)[,\s]+(?:from now on|going forward)\s*[.!]?$", re.I | re.S)
_ALWAYS = re.compile(r"^(always|never)\s+(.+)$", re.I | re.S)

_PREF_WORDS = re.compile(r"\b(prefer|preference|like|love|hate|dislike|don'?t like|rather|want|style|tone|format|"
                         r"short|concise|always|never|instead of|don'?t)\b", re.I)
_PERSON = re.compile(r"(?i:\b(my|our)\s+(friend|boss|advisor|adviser|professor|prof|teacher|instructor|mom|mother|dad|father|"
                     r"brother|sister|girlfriend|boyfriend|partner|wife|husband|roommate|manager|ta|teammate|coworker|"
                     r"colleague|co-?founder|client|mentor|cousin|recruiter|lab partner)\b)|^[A-Z][a-z]+ (is|was) my\b")
_WORKFLOW = re.compile(r"\b(before|after|whenever|when i|then|workflow|steps?|process|deploy|commit|push|release|"
                       r"run the tests|pull request|PR)\b", re.I)
_GLOBAL_WORDS = re.compile(r"\b(everywhere|globally|in general|across (?:all )?(?:my )?projects|for all (?:my )?projects|"
                           r"about me|for every project)\b", re.I)
_HERE_WORDS = re.compile(r"\b(this|the current) (project|repo|codebase|topic|chat)\b|\bin here\b|\bhere\b", re.I)
_PERSONAL = re.compile(r"\b(i|i'm|i've|i'd|my|me|mine)\b", re.I)
_NAMED = re.compile(r"\b(?:for|in|on|about)\s+(?:the\s+)?([\w.\-]+)(?:\s+(?:project|repo))?\b", re.I)


@dataclass
class Command:
    action: str  # "remember" | "forget" | "forget_id" | "restore_id"
    text: str
    kind: str = "fact"
    preference: bool = False


def _strip_prefix(text: str) -> str:
    return _PREFIX.sub("", (text or "").replace("’", "'"), count=1).strip()


def parse_command(message: str) -> Command | None:
    """Fast, deterministic: does this chat message ask TanayOS to remember/forget something?"""
    raw = (message or "").strip()
    if not raw or raw.startswith("/") or len(raw) > 600:
        return None
    m = FORGET_ID.match(raw)
    if m:
        return Command("forget_id", m.group(1).lower())
    m = RESTORE_ID.match(raw)
    if m:
        return Command("restore_id", m.group(1).lower())
    t = _strip_prefix(raw)
    if t.endswith("?") or re.match(r"^(do|did|can|could|will|would) you\b", t, re.I):
        return None  # "do you remember…?" is a question, not a command
    m = _FORGET.match(t)
    if m:
        return Command("forget", clean_text(m.group(1)))
    m = _REMEMBER.match(t)
    if m:
        body = m.group(1).strip()
        if re.match(r"^(to|when|how|where|what|why|who|if|this\??$)\b", body, re.I) or len(body) < 3:
            return None  # "remember to buy milk" is a reminder (todoist), "remember when…" is chat
        body = clean_text(body)
        return Command("remember", body, kind=classify_kind(body))
    m = _FROM_NOW.match(t)
    if m:
        body = clean_text(m.group(1))
        return Command("remember", body, kind="preference", preference=True) if len(body) >= 3 else None
    m = _FROM_NOW_END.match(t)
    if m:
        body = clean_text(m.group(1))
        return Command("remember", body, kind="preference", preference=True) if len(body) >= 3 else None
    m = _ALWAYS.match(t)
    if m:
        word, rest = m.group(1).lower(), m.group(2).strip()
        first = rest.split()[0].lower().strip(",.;:!") if rest.split() else ""
        if word == "never" and first in ("mind", "minded"):
            return None
        if first.endswith("ing") or first in ("been", "was", "is", "are", "had", "have", "seems", "get", "gets", "happens"):
            return None  # "always getting this error" is a complaint, not a rule
        body = clean_text(f"{word} {rest}")
        return Command("remember", body, kind="preference", preference=True)
    return None


def classify_kind(text: str) -> str:
    if _PERSON.search(text):
        return "person"
    if _PREF_WORDS.search(text):
        return "preference"
    if _WORKFLOW.search(text):
        return "workflow"
    return "fact"


# ---------------------------------------------------------------- scopes

def chat_scope(orch, topic: str | None) -> str:
    """The scope of a topic chat: project:<id> for project topics, topic:<id> for custom topics, else global."""
    if not topic or topic == GENERAL_TOPIC:
        return "global"
    try:
        if orch.project_config(topic) is not None:
            return f"project:{topic}"
    except Exception:
        pass
    try:
        if orch.db.custom_topic(topic) is not None:
            return f"topic:{topic}"
    except Exception:
        pass
    return "global"


def recall_scopes(orch, project: str | None, topic: str | None) -> list[str]:
    """Most specific first; always ends with global."""
    out: list[str] = []
    if project:
        out.append(f"project:{project}")
    ts = chat_scope(orch, topic)
    if ts != "global" and ts not in out:
        out.append(ts)
    out.append("global")
    return out


def explicit_scope(orch, text: str, topic: str | None, *, preference: bool = False) -> str:
    """Where an explicit "remember…" goes: a named project > "everywhere" > "this project" > personal facts are
    global > the current chat's scope."""
    for m in _NAMED.finditer(text):
        try:
            cfg = orch.resolve_project(m.group(1))
        except Exception:
            cfg = None
        if cfg is not None:
            return f"project:{cfg.id}"
    if _GLOBAL_WORDS.search(text):
        return "global"
    here = chat_scope(orch, topic)
    if _HERE_WORDS.search(text):
        return here
    if _PERSONAL.search(text) and not preference:
        return "global"
    return here


def scope_label(orch, scope: str) -> str:
    if scope == "global":
        return "you"
    kind, _, sid = scope.partition(":")
    name = sid
    try:
        if kind == "project":
            cfg = orch.project_config(sid)
            name = cfg.name if cfg else sid
        else:
            row = orch.db.custom_topic(sid)
            name = row["title"] if row else sid
    except Exception:
        pass
    return name


# ---------------------------------------------------------------- automatic capture

AUTO_SYSTEM = """You extract long-term memory for a personal assistant from the USER's own chat messages.
Return at most 3 items, and usually ZERO. Only include something if it is ALL of:
- stated by the user about themselves, their preferences, how they like to work, a stable fact about their projects,
  or a person in their life (name + role);
- durable: still true weeks from now (not a one-off task, request, bug, question, deadline or plan for today);
- not already in the "Already remembered" list.
NEVER include: passwords, keys, tokens, codes, account/card/phone numbers, email addresses, anything quoted from or
about the content of emails, health/financial details, or guesses. Do not infer — only what the user plainly said.
Write each item as one short sentence in the user's voice (e.g. "I prefer pnpm over npm"), max 150 characters.
scope: "user" for things about the user in general, "topic" for things specific to this chat's project/topic.
kind: preference | fact | workflow | person. confidence: 0-1 that this is durable and correctly stated.
If nothing qualifies, return {"items": []}."""

AUTO_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "maxItems": AUTO_MAX,
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "scope": {"type": "string", "enum": ["user", "topic"]},
                    "confidence": {"type": "number"},
                },
                "required": ["text", "kind", "scope", "confidence"],
            },
        }
    },
    "required": ["items"],
}


def usable_user_message(text: str) -> bool:
    t = (text or "").strip()
    if not t or t.startswith("/") or len(t) > 2000:
        return False
    if parse_command(t) is not None:
        return False  # explicit memory commands are handled deterministically
    if is_email_content(t) or is_sensitive(t):
        return False  # pasted/quoted email or anything secret-looking: never sent to the model
    return True


def provider_for(orch) -> Any | None:
    """The local Ollama provider (the answerer's, else a fresh one). Tests monkeypatch this."""
    local = getattr(getattr(orch, "answerer", None), "local", None)
    if local is not None and hasattr(local, "classify_messages"):
        return local
    try:
        from tanayos_router.ollama import OllamaProvider
        from tanayos_router.settings import coerce_settings

        return OllamaProvider(coerce_settings(orch.settings))
    except Exception as exc:  # router package missing / misconfigured
        log.info("memory auto-capture: no local model provider (%r)", exc)
        return None


async def propose(provider, messages: list[str], existing: list[str], topic_label: str) -> list[dict]:
    """Ask the local model for durable items; returns raw proposals (filtered later)."""
    listing = "\n".join(f"- {m[:500]}" for m in messages)
    known = "\n".join(f"- {e}" for e in existing[:40]) or "(none)"
    prompt = (f"Chat topic: {topic_label}\n\nAlready remembered:\n{known}\n\n"
              f"The user's recent messages (oldest first):\n{listing}\n\nReturn JSON.")
    msgs = [{"role": "system", "content": AUTO_SYSTEM}, {"role": "user", "content": prompt}]
    out = await provider.classify_messages(msgs, AUTO_SCHEMA, timeout=60)
    items = out.get("items") if isinstance(out, dict) else None
    return [i for i in (items or []) if isinstance(i, dict)][:AUTO_MAX]


def filter_proposals(proposals: list[dict], existing: list[dict], user_messages: list[str]) -> list[dict]:
    """Strict post-filter: drop secrets/email content/long/low-confidence/duplicates/things the user didn't say."""
    said = " ".join(user_messages).lower()
    out: list[dict] = []
    for p in proposals:
        text = clean_text(str(p.get("text") or ""))
        kind = p.get("kind") if p.get("kind") in KINDS else "fact"
        try:
            conf = float(p.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        if not text or len(text) > MAX_TEXT or conf < AUTO_MIN_CONFIDENCE:
            continue
        if is_sensitive(text) or is_email_content(text) or re.search(r"\be-?mails?\b|\binbox\b", text, re.I):
            continue
        # grounded: most of its content words must appear in what the user actually wrote
        words = [w for w in re.findall(r"[a-z0-9][a-z0-9+#.\-]{2,}", text.lower())
                 if w not in ("the", "and", "for", "with", "prefer", "prefers", "user", "always", "never")]
        if words and sum(1 for w in words if w in said) / len(words) < 0.5:
            continue
        if any(similarity(text, e["text"]) >= 0.6 for e in existing) or any(similarity(text, o["text"]) >= 0.6 for o in out):
            continue
        out.append({"text": text, "kind": kind, "scope": p.get("scope") or "user", "confidence": round(conf, 2)})
    return out[:AUTO_MAX]


_locks: dict[str, asyncio.Lock] = {}


async def note_user_message(orch, store: MemoryStore, conversation_id: str) -> list[dict]:
    """Count a user message for its topic; every AUTO_EVERY messages run an automatic proposal.
    Returns the items stored (usually [])."""
    if not store.settings()["auto_capture"]:
        return []
    try:
        topic = orch.db.conversation_topic(conversation_id) or GENERAL_TOPIC
    except Exception:
        topic = GENERAL_TOPIC
    key = f"auto_count:{topic}"
    n = int(store.get_kv(key, 0) or 0) + 1
    if n < AUTO_EVERY:
        store.set_kv(key, n)
        return []
    store.set_kv(key, 0)
    lock = _locks.setdefault(topic, asyncio.Lock())
    if lock.locked():
        return []
    async with lock:
        return await auto_capture(orch, store, conversation_id, topic)


async def auto_capture(orch, store: MemoryStore, conversation_id: str, topic: str) -> list[dict]:
    history = orch.db.chat_history(conversation_id, limit=AUTO_EVERY * 4)
    users = [m for m in history if m.role == "user" and usable_user_message(m.content)][-AUTO_EVERY:]
    if not users:
        return []
    provider = provider_for(orch)
    if provider is None:
        return []
    here = chat_scope(orch, topic)
    scopes = ["global"] + ([here] if here != "global" else [])
    existing = [i for s in scopes for i in store.list(scope=s)]
    texts = [m.content for m in users]
    try:
        raw = await propose(provider, texts, [e["text"] for e in existing], scope_label(orch, here))
    except Exception as exc:
        log.info("memory auto-capture skipped: %r", exc)
        return []
    stored = []
    for p in filter_proposals(raw, existing, texts):
        scope = here if p["scope"] == "topic" else "global"
        try:
            stored.append(store.add(p["text"], scope=scope, kind=p["kind"], source=f"auto:{users[-1].id}",
                                    origin="auto", pinned=False, confidence=p["confidence"]))
        except ValueError:
            continue
    if stored:
        log.info("memory auto-capture stored %d item(s) for topic %s", len(stored), topic)
    return stored
