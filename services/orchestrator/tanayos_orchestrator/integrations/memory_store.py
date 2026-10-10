"""Memory store: small, local, user-reviewable facts/preferences in data/memory.sqlite.

Items: {id, scope, kind, text, source, origin, created_at, last_used_at, pinned, reviewed, confidence}
- scope: "global" | "project:<id>" | "topic:<id>"
- kind: "preference" | "fact" | "workflow" | "person"
- origin: "explicit" (chat "remember that…") | "auto" (proposed by the local model) | "manual" (Settings)

Recall is deliberately simple (no vectors): scope match + keyword overlap + recency + pinned/confidence.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCOPE_RE = re.compile(r"^(global|project:[\w.\-]+|topic:[\w.\-]+)$")
KINDS = ("preference", "fact", "workflow", "person")
ORIGINS = ("explicit", "auto", "manual")
MAX_TEXT = 200

CONTEXT_MAX_LINES = 12
CONTEXT_MAX_CHARS = 1200
CONTEXT_HEADER = "## What TanayOS remembers about you / this project"
CONTEXT_NOTE = "(saved by the user; \"I\"/\"my\" = the user. Follow these unless the current message says otherwise.)"

_STOP = set("""
a an the and or but if then so to of in on at for from by with without about into over under up down out as is are
was were be been being am do does did doing have has had having i me my mine we our you your it its this that these
those there here what which who whom whose when where why how can could should would will shall may might must not no
yes please just also too very really more most less much many some any all each every one two use using used like want
need make get got let lets thing things stuff way always never now from-now-on remember note don't dont i'm im it's
""".split())

# Things that must never be stored: credentials, keys, card/account numbers, email addresses.
_SECRET_PATTERNS = [
    re.compile(r"\b(pass(word|code|phrase)?|pwd|passwd|pin(\s*(code|number))?|ssn|social security( number)?|"
               r"api[\s_-]?keys?|secret|tokens?|private key|credit card( number)?|card number|cvv|cvc|bank account|"
               r"routing number|account number|2fa code|otp|one[- ]time code|recovery codes?|seed phrase|login code)"
               r"\s*(is|are|was|:|=)\s*\S", re.I),
    re.compile(r"\bmy\s+(\w+\s+)?(pass(word|code|phrase)?|pin|ssn|social security|api[\s_-]?keys?|secrets?|tokens?|"
               r"credit card|card number|cvv|bank account|routing number|account number|seed phrase|recovery codes?)\b",
               re.I),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),  # email addresses
    re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_\-]{12,}"),  # API keys
    re.compile(r"\b(ghp|gho|ghs|github_pat|xox[abprs]|AKIA|AIza)[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b\d(?:[\s-]?\d){8,}\b"),  # long digit runs: card/account/phone numbers
    re.compile(r"\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{28,}\b"),  # high-entropy blobs
]

# Text that is (or quotes) email content: never stored.
_EMAIL_CONTENT = re.compile(
    r"(\b(the|that|this|an?|his|her|their|your|my)\s+e-?mails?\s+(from|says?|said|mentions?|about|asks?|wants?)\b|"
    r"\bemailed me\b|\bin my inbox\b|\bfrom (my )?(inbox|gmail)\b|^\s*(from|subject|to|cc):\s|"
    r"-----\s*original message|forwarded message|\bwrote:\s*$)",
    re.I | re.M,
)


def is_sensitive(text: str) -> bool:
    return any(p.search(text or "") for p in _SECRET_PATTERNS)


def is_email_content(text: str) -> bool:
    return bool(_EMAIL_CONTENT.search(text or ""))


def tokens(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9][a-z0-9+#.\-]*", (text or "").lower()):
        w = w.strip(".-")
        if len(w) < 2 or w in _STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]  # crude plural folding: "tests" ~ "test"
        out.add(w)
    return out


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 1.0 if (a or "").strip().lower() == (b or "").strip().lower() else 0.0
    return len(ta & tb) / len(ta | tb)


def clean_text(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").replace("’", "'")).strip().strip("\"'`").strip()
    t = t.rstrip(" .,;:!")
    if t:
        t = t[:1].upper() + t[1:]
    return t


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class MemoryError(ValueError):
    """Invalid input (bad scope/kind/text, or something we refuse to store)."""


class MemoryStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS memory_items (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'manual',
                origin TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT NOT NULL,
                last_used_at TEXT,
                pinned INTEGER NOT NULL DEFAULT 0,
                reviewed INTEGER NOT NULL DEFAULT 1,
                confidence REAL NOT NULL DEFAULT 1.0
            );
            CREATE INDEX IF NOT EXISTS memory_items_scope ON memory_items(scope);
            CREATE TABLE IF NOT EXISTS memory_kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # ---- rows
    @staticmethod
    def _row(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"], "scope": r["scope"], "kind": r["kind"], "text": r["text"], "source": r["source"],
            "origin": r["origin"], "created_at": r["created_at"], "last_used_at": r["last_used_at"],
            "pinned": bool(r["pinned"]), "reviewed": bool(r["reviewed"]), "confidence": float(r["confidence"]),
        }

    @staticmethod
    def validate(*, text: str | None = None, scope: str | None = None, kind: str | None = None) -> str | None:
        if scope is not None and not SCOPE_RE.match(scope):
            raise MemoryError(f"invalid scope {scope!r} (use global, project:<id> or topic:<id>)")
        if kind is not None and kind not in KINDS:
            raise MemoryError(f"invalid kind {kind!r} (use one of {', '.join(KINDS)})")
        if text is None:
            return None
        t = clean_text(text)
        if not t:
            raise MemoryError("memory text is empty")
        if len(t) > MAX_TEXT:
            raise MemoryError(f"memory text is too long ({len(t)} > {MAX_TEXT} characters)")
        if is_sensitive(t):
            raise MemoryError("memory can't hold passwords, keys, account numbers or email addresses")
        if is_email_content(t):
            raise MemoryError("memory never stores email content")
        return t

    def get(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM memory_items WHERE id=?", (item_id,)).fetchone()
        return self._row(r) if r else None

    def add(self, text: str, *, scope: str = "global", kind: str = "fact", source: str = "manual",
            origin: str = "manual", pinned: bool = False, confidence: float = 1.0,
            reviewed: bool | None = None) -> dict[str, Any]:
        t = self.validate(text=text, scope=scope, kind=kind)
        if origin not in ORIGINS:
            raise MemoryError(f"invalid origin {origin!r}")
        reviewed = (origin != "auto") if reviewed is None else reviewed
        item_id = "mem_" + uuid.uuid4().hex[:10]
        with self._lock:
            self.conn.execute(
                "INSERT INTO memory_items (id, scope, kind, text, source, origin, created_at, last_used_at, pinned,"
                " reviewed, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (item_id, scope, kind, t, source[:120], origin, _iso(_now()), None, int(pinned), int(reviewed),
                 max(0.0, min(1.0, float(confidence)))),
            )
        return self.get(item_id)  # type: ignore[return-value]

    def update(self, item_id: str, **changes: Any) -> dict[str, Any] | None:
        allowed = {"text", "scope", "kind", "pinned", "reviewed", "confidence"}
        changes = {k: v for k, v in changes.items() if k in allowed and v is not None}
        if "text" in changes:
            changes["text"] = self.validate(text=changes["text"])
        self.validate(scope=changes.get("scope"), kind=changes.get("kind"))
        if self.get(item_id) is None:
            return None
        if changes:
            for b in ("pinned", "reviewed"):
                if b in changes:
                    changes[b] = int(bool(changes[b]))
            if any(k in changes for k in ("text", "scope", "kind", "pinned")):
                changes.setdefault("reviewed", 1)  # touching an auto item in Settings = reviewing it
            cols = ", ".join(f"{k}=?" for k in changes)
            with self._lock:
                self.conn.execute(f"UPDATE memory_items SET {cols} WHERE id=?", (*changes.values(), item_id))
        return self.get(item_id)

    def delete(self, item_id: str) -> bool:
        with self._lock:
            return self.conn.execute("DELETE FROM memory_items WHERE id=?", (item_id,)).rowcount > 0

    def clear_scope(self, scope: str) -> int:
        with self._lock:
            if scope == "all":
                return self.conn.execute("DELETE FROM memory_items").rowcount
            self.validate(scope=scope)
            return self.conn.execute("DELETE FROM memory_items WHERE scope=?", (scope,)).rowcount

    def list(self, *, scope: str | None = None, q: str | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM memory_items", []
        if scope:
            sql += " WHERE scope=?"
            params.append(scope)
        sql += " ORDER BY pinned DESC, created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            items = [self._row(r) for r in self.conn.execute(sql, params).fetchall()]
        if q and q.strip():
            ql = q.strip().lower()
            qt = tokens(q)
            items = [i for i in items if ql in i["text"].lower() or ql in i["scope"].lower()
                     or (qt and qt & tokens(i["text"]))]
        return items

    def find_similar(self, text: str, scope: str | None = None, threshold: float = 0.75) -> dict[str, Any] | None:
        best, best_s = None, 0.0
        for i in self.list(scope=scope):
            s = similarity(text, i["text"])
            if s > best_s:
                best, best_s = i, s
        return best if best is not None and best_s >= threshold else None

    def best_match(self, query: str, scopes: list[str] | None = None) -> dict[str, Any] | None:
        """For "forget that …": the item that best matches the query (substring wins, else token overlap)."""
        ql = clean_text(query).lower()
        qt = tokens(query)
        items = [i for i in self.list() if scopes is None or i["scope"] in scopes] or self.list()
        best, best_s = None, 0.0
        for i in items:
            tl = i["text"].lower()
            if ql and (ql in tl or tl in ql):
                s = 2.0 + len(ql) / max(len(tl), 1)
            else:
                it = tokens(i["text"])
                s = (len(qt & it) / max(len(qt), 1)) if qt and it else 0.0
            if s > best_s:
                best, best_s = i, s
        return best if best_s >= 0.5 else None

    def touch(self, ids: list[str]) -> None:
        if not ids:
            return
        with self._lock:
            self.conn.executemany("UPDATE memory_items SET last_used_at=? WHERE id=?",
                                  [(_iso(_now()), i) for i in ids])

    # ---- settings / counters
    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._lock:
            r = self.conn.execute("SELECT value FROM memory_kv WHERE key=?", (key,)).fetchone()
        if r is None:
            return default
        try:
            return json.loads(r["value"])
        except ValueError:
            return default

    def set_kv(self, key: str, value: Any) -> None:
        with self._lock:
            self.conn.execute("INSERT INTO memory_kv (key, value) VALUES (?, ?) "
                              "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    def settings(self) -> dict[str, Any]:
        return {"auto_capture": bool(self.get_kv("auto_capture", True))}

    def update_settings(self, **kw: Any) -> dict[str, Any]:
        if kw.get("auto_capture") is not None:
            self.set_kv("auto_capture", bool(kw["auto_capture"]))
        return self.settings()

    # ---- recall
    def recall(self, scopes: list[str], message: str = "", *, max_lines: int = CONTEXT_MAX_LINES,
               max_chars: int = CONTEXT_MAX_CHARS, now: datetime | None = None) -> list[dict[str, Any]]:
        """Pinned + most relevant items for these scopes (first scope = most specific)."""
        if not scopes:
            return []
        now = now or _now()
        qt = tokens(message)
        ph = ",".join("?" * len(scopes))
        with self._lock:
            rows = [self._row(r) for r in self.conn.execute(
                f"SELECT * FROM memory_items WHERE scope IN ({ph})", scopes).fetchall()]
        scored = []
        for i in rows:
            it = tokens(i["text"])
            overlap = len(qt & it) / max(len(it), 1) if qt and it else 0.0
            if i["origin"] == "auto" and not i["reviewed"] and not i["pinned"] and overlap == 0 \
                    and i["confidence"] < 0.8:
                continue  # unreviewed, low-confidence auto items only surface when they're on-topic
            ref = _parse(i["last_used_at"]) or _parse(i["created_at"]) or now
            age_days = max((now - ref).total_seconds() / 86400, 0)
            scope_w = 2.0 if i["scope"] != "global" else 1.0
            s = (10.0 if i["pinned"] else 0.0) + scope_w + 3.0 * overlap + 0.6 * math.exp(-age_days / 30) \
                + 0.4 * i["confidence"]
            scored.append((s, i))
        scored.sort(key=lambda x: (-x[0], x[1]["created_at"]))
        return [i for _, i in scored[:max_lines]]


def format_context(groups: list[tuple[str, list[dict[str, Any]]]], *, max_lines: int = CONTEXT_MAX_LINES,
                   max_chars: int = CONTEXT_MAX_CHARS) -> str:
    """groups: [(heading, items)] in display order. Hard caps: max_lines item lines and max_chars total."""
    out = [CONTEXT_HEADER, CONTEXT_NOTE]
    used = len(out[0]) + len(out[1]) + 2
    lines = 0
    for heading, items in groups:
        if not items or lines >= max_lines:
            continue
        block: list[str] = []
        h = f"{heading}:"
        cost = len(h) + 1
        for i in items:
            if lines + len(block) >= max_lines:
                break
            line = f"- {i['text']}"
            if used + cost + len(line) + 1 > max_chars:
                break
            block.append(line)
            cost += len(line) + 1
        if block:
            out.append(h)
            out.extend(block)
            used += cost
            lines += len(block)
    return "\n".join(out) if lines else ""
