"""Chat parsing for the Todoist integration: regex first (fast, offline), local model only to split an awkward
due date out of a reminder. Todoist itself parses natural-language `due_string`s ("tomorrow at 5pm", "every
monday", "in 3 days", "oct 12"), so we only need to find the date phrase, not resolve it.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger("tanayos.integrations.todoist")

_I = re.IGNORECASE

_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_TIME = r"\d{1,2}(?::\d{2})?\s*(?:am|pm)"

DATE_RES = [
    re.compile(rf"\b(?:every|each)\s+(?:other\s+)?(?:day|weekday|week|month|morning|evening|night|{_DAY})"
               rf"(?:\s+(?:at\s+)?(?:{_TIME}|noon|\d{{1,2}}:\d{{2}}))?", _I),
    re.compile(r"\b(?:by\s+|before\s+)?(?:the\s+)?end\s+of\s+(?:the\s+)?(?:day|week|month)\b", _I),
    re.compile(rf"\b(?:(?:by|on|before|due)\s+)?(?:(?:this|next)\s+(?:{_DAY}|week|weekend|month)|today|tonight|tomorrow"
               rf"|tmrw|{_DAY})(?:\s+(?:morning|afternoon|evening|night))?\b", _I),
    re.compile(r"\bin\s+(?:\d+|a|an|one|two|three|four|five|ten)\s+(?:minutes?|mins?|hours?|hrs?|days?|weeks?|months?)\b",
               _I),
    re.compile(rf"\b(?:(?:by|on|before|due)\s+)?{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b", _I),
    re.compile(r"\b(?:(?:by|on|before|due)\s+)?\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", _I),
    re.compile(rf"\b(?:(?:at|by|@)\s*)?{_TIME}\b|\bat\s+\d{{1,2}}:\d{{2}}\b|\b(?:at|by)\s+(?:noon|midnight)\b", _I),
]
_LEADING_PREP = re.compile(r"^(?:by|on|before|due)\s+", _I)
_PRIORITY = re.compile(r"(?:^|\s)(?:!!([1-4])|\bp([1-4])\b)", _I)
_HASHTAG = re.compile(r"(?:^|\s)#([\w-]+)")
_DATEISH = re.compile(r"\b(?:next|after|before|until|end|week|noon|morning|evening|night|weekend|\d)\b", _I)

_TODO_WORDS = r"(?:todoist|to-?do(?:\s*list)?|to\s+do\s+list|todos|reminders?)"

ADD_RES = [
    re.compile(r"^(?:hey\s+|ok\s+)?(?:please\s+)?(?:can|could|would)?\s*(?:you\s+)?(?:please\s+)?remind\s+me\s+"
               r"(?P<body>.+)$", _I),
    re.compile(rf"^(?:please\s+)?(?:can\s+you\s+|could\s+you\s+)?(?:please\s+)?(?:add|put)\s+(?P<body>.+?)\s+"
               rf"(?:to|on|in(?:to)?)\s+(?:my\s+)?{_TODO_WORDS}(?P<tail>(?:\s+.*)?)$", _I),
    re.compile(r"^(?:todoist|todo|to-?do)\s*[:\-]\s*(?P<body>.+)$", _I),
]

LIST_RES = [
    re.compile(rf"\b(?:what'?s|what\s+is|whats|what\s+do\s+i\s+have|show(?:\s+me)?|list|read(?:\s+me)?|anything|any)\b"
               rf".*\b{_TODO_WORDS}\b", _I),
    re.compile(rf"^\s*(?:my\s+)?{_TODO_WORDS}\s*(?:for\s+)?(?:today|overdue|this\s+week)?\s*\??\s*$", _I),
    re.compile(r"\bwhat(?:'s|\s+is)?\s+(?:due|overdue)\s+(?:today|in\s+todoist)\b", _I),
]

DONE_RES = [
    re.compile(r"^(?:please\s+)?(?:mark|set)\s+(?P<q>.+?)\s+(?:as\s+)?(?:done|complete[d]?|finished)"
               r"(?P<todo>\s+(?:in|on)\s+todoist)?\s*[.!]?$", _I),
    re.compile(r"^(?:please\s+)?(?:check|tick|cross)\s+off\s+(?P<q>.+?)(?P<todo>\s+(?:in|on|from)\s+(?:my\s+)?"
               r"(?:todoist|to-?do\s*list))?\s*[.!]?$", _I),
    re.compile(r"^(?:please\s+)?complete\s+(?P<q>.+?)(?P<todo>\s+(?:in|on)\s+todoist)\s*[.!]?$", _I),
]


@dataclass
class AddRequest:
    content: str
    due_string: str | None = None
    priority: int | None = None
    project_word: str | None = None
    labels: list[str] = field(default_factory=list)


@dataclass
class Intent:
    kind: str  # "add" | "list" | "done"
    add: AddRequest | None = None
    scope: str = "today"  # list: today | overdue | week
    query: str = ""  # done
    explicit: bool = False  # the message names Todoist / the todo list


def _clean(text: str) -> str:
    text = re.sub(r"\s{2,}", " ", text).strip(" \t,;:-")
    text = re.sub(r"\s+(?:by|on|at|before|due|for)$", "", text, flags=_I)
    text = re.sub(r"[.!?]+$", "", text).strip()
    return text


def extract_due(text: str) -> tuple[str, str | None]:
    """Remove date/time phrases from `text`. Returns (rest, due_string|None)."""
    spans: list[tuple[int, int]] = []
    for rx in DATE_RES:
        for m in rx.finditer(text):
            a, b = m.span()
            if a == b or any(a < y and b > x for x, y in spans):
                continue
            spans.append((a, b))
    if not spans:
        return text, None
    spans.sort()
    parts = [_LEADING_PREP.sub("", text[a:b].strip()) for a, b in spans]
    rest = text
    for a, b in reversed(spans):
        rest = rest[:a] + " " + rest[b:]
    due = " ".join(p for p in parts if p)
    due = re.sub(r"\btmrw\b", "tomorrow", due, flags=_I)
    return rest, (due or None)


def parse_add(body: str, tail: str = "") -> AddRequest | None:
    text = body.strip()
    project_word = None
    if tail:
        m = re.search(r"\b(?:for|in|under)\s+(?:the\s+)?(?:project\s+)?([\w-]+)", tail, _I)
        if m:
            project_word = m.group(1)
            tail = tail[: m.start()] + tail[m.end():]
        text = f"{text} {tail.strip()}".strip()
    m = _HASHTAG.search(text)
    if m:
        project_word = project_word or m.group(1)
        text = text[: m.start()] + text[m.end():]
    priority = None
    pm = _PRIORITY.search(text)
    if pm:
        n = int(pm.group(1) or pm.group(2))
        priority = 5 - n  # Todoist API: 4 = p1 (urgent) … 1 = p4 (normal)
        text = text[: pm.start()] + " " + text[pm.end():]
    rest, due = extract_due(text)
    rest = re.sub(r"^(?:to|that|about|i\s+(?:need|have)\s+to)\s+", "", rest.strip(), flags=_I)
    content = _clean(rest)
    if not content:
        return None
    return AddRequest(content=content[0].upper() + content[1:], due_string=due, priority=priority,
                      project_word=project_word)


def parse(message: str) -> Intent | None:
    msg = (message or "").strip()
    if not msg or len(msg) > 400 or "\n" in msg.strip():
        return None
    explicit = bool(re.search(rf"\b{_TODO_WORDS}\b", msg, _I))
    for rx in DONE_RES:
        m = rx.match(msg)
        if m:
            q = _clean(re.sub(r"^(?:the\s+|my\s+)", "", m.group("q").strip(), flags=_I))
            if q:
                return Intent("done", query=q, explicit=explicit or bool(m.groupdict().get("todo")))
    for rx in ADD_RES:
        m = rx.match(msg)
        if m:
            add = parse_add(m.group("body"), (m.groupdict().get("tail") or ""))
            if add:
                return Intent("add", add=add, explicit=explicit)
    for rx in LIST_RES:
        if rx.search(msg):
            low = msg.lower()
            scope = "overdue" if "overdue" in low and "today" not in low else (
                "week" if re.search(r"this\s+week|upcoming|next\s+7", low) else "today")
            return Intent("list", scope=scope, explicit=True)
    return None


SPLIT_SCHEMA = {
    "type": "object",
    "properties": {"content": {"type": "string"}, "due_string": {"type": "string"}},
    "required": ["content", "due_string"],
}
SPLIT_SYSTEM = ("Split a reminder into the task text and its due date phrase. due_string must be a short English "
                "date phrase Todoist understands (e.g. 'tomorrow at 5pm', 'next friday', 'oct 12', 'in 3 days') or "
                "'' if there is none. content is the task without the date words. Reply with JSON only.")


async def llm_split(orch, add: AddRequest, *, timeout: float = 6.0) -> AddRequest:
    """When the regex found no date but the text looks date-ish, ask the local model (Ollama) to split it.
    Any failure (Ollama down, odd output) returns `add` unchanged."""
    if add.due_string or not _DATEISH.search(add.content):
        return add
    settings = getattr(orch, "settings", None)
    if settings is None or getattr(settings, "force_fallbacks", False):
        return add
    try:
        from tanayos_router.ollama import OllamaProvider  # type: ignore

        provider = OllamaProvider(settings)
        res = await asyncio.wait_for(provider.classify(add.content, SPLIT_SCHEMA, system=SPLIT_SYSTEM), timeout)
    except Exception as exc:  # noqa: BLE001 — the model is an optional nicety
        log.debug("todoist due-date split via local model failed: %r", exc)
        return add
    content = _clean(str(res.get("content") or ""))
    due = str(res.get("due_string") or "").strip()
    if not content or not due or len(due) > 40:
        return add
    words = set(add.content.lower().split())
    if not set(content.lower().split()) <= words | {"the", "a", "to"}:
        return add  # the model rewrote the task: don't trust it
    return AddRequest(content=content[0].upper() + content[1:], due_string=due, priority=add.priority,
                      project_word=add.project_word, labels=add.labels)
