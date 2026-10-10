"""data/school.sqlite — deadlines from Brightspace (iCal feed) and Gradescope (extension sync), reminder bookkeeping,
settings. Brightspace/Gradescope duplicates are merged at read time by (course, normalized title, due within 12 h)."""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .school_ics import normalize_title

DEFAULT_SETTINGS: dict[str, Any] = {
    "reminders_hours": [72, 24, 3],  # 3 days, 1 day, 3 hours before
    "notifications": True,
    "todoist": False,
    "skip_types": [],  # e.g. ["discussion"] → no reminders for discussions
}

DEDUPE_WINDOW = timedelta(hours=12)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS deadlines (
  uid TEXT PRIMARY KEY,
  source TEXT NOT NULL,            -- brightspace | gradescope
  course TEXT NOT NULL DEFAULT '', -- "CS373"
  course_name TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'other',  -- assignment | quiz | exam | discussion | other
  due_at TEXT NOT NULL,            -- ISO-8601 UTC
  url TEXT NOT NULL DEFAULT '',
  submitted INTEGER NOT NULL DEFAULT 0,  -- from Gradescope
  status TEXT NOT NULL DEFAULT '',
  scope TEXT NOT NULL DEFAULT '',  -- gradescope course id; brightspace feed
  norm_title TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS deadlines_due ON deadlines(due_at);
CREATE TABLE IF NOT EXISTS done (key TEXT PRIMARY KEY, at TEXT NOT NULL);           -- user marked done
CREATE TABLE IF NOT EXISTS notified (key TEXT PRIMARY KEY, at TEXT NOT NULL);       -- reminder sent
CREATE TABLE IF NOT EXISTS pushed (key TEXT PRIMARY KEY, at TEXT NOT NULL, ref TEXT); -- sent to Todoist
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Deadline:
    uid: str
    source: str
    course: str
    title: str
    type: str
    due_at: datetime
    url: str = ""
    submitted: bool = False
    status: str = ""
    scope: str = ""
    course_name: str = ""
    updated_at: str = ""

    @property
    def norm(self) -> str:
        return normalize_title(self.title, self.course)


class SchoolStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    # ---- kv / settings
    def get_kv(self, k: str, default: Any = None) -> Any:
        row = self._db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["v"])
        except ValueError:
            return default

    def set_kv(self, k: str, v: Any) -> None:
        with self._lock:
            self._db.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                             (k, json.dumps(v)))

    def settings(self) -> dict[str, Any]:
        s = dict(DEFAULT_SETTINGS)
        s.update(self.get_kv("settings", {}) or {})
        return s

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_kv("settings", {}) or {}
        cur.update({k: v for k, v in patch.items() if k in DEFAULT_SETTINGS and v is not None})
        self.set_kv("settings", cur)
        return self.settings()

    # ---- deadlines
    def replace_source(self, source: str, items: Iterable[Deadline], *, scopes: Iterable[str] | None = None) -> dict:
        """Upsert `items`; rows of `source` (limited to `scopes` when given) that aren't in `items` are removed."""
        items = list(items)
        now = iso(utcnow())
        keep = {d.uid for d in items}
        added = 0
        with self._lock:
            self._db.execute("BEGIN")
            try:
                existing = {r["uid"] for r in self._db.execute("SELECT uid FROM deadlines WHERE source=?", (source,))}
                for d in items:
                    added += d.uid not in existing
                    self._db.execute(
                        """INSERT INTO deadlines(uid,source,course,course_name,title,type,due_at,url,submitted,status,
                                                 scope,norm_title,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(uid) DO UPDATE SET course=excluded.course, course_name=excluded.course_name,
                             title=excluded.title, type=excluded.type, due_at=excluded.due_at, url=excluded.url,
                             submitted=excluded.submitted, status=excluded.status, scope=excluded.scope,
                             norm_title=excluded.norm_title, updated_at=excluded.updated_at""",
                        (d.uid, source, d.course, d.course_name, d.title, d.type, iso(d.due_at), d.url,
                         int(d.submitted), d.status, d.scope, d.norm, now))
                removed = 0
                if scopes is None:
                    stale = [u for u in existing if u not in keep]
                else:
                    sc = list(scopes)
                    stale = [r["uid"] for r in self._db.execute(
                        f"SELECT uid FROM deadlines WHERE source=? AND scope IN ({','.join('?' * len(sc))})",
                        (source, *sc))] if sc else []
                    stale = [u for u in stale if u not in keep]
                for u in stale:
                    self._db.execute("DELETE FROM deadlines WHERE uid=?", (u,))
                    removed += 1
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return {"total": len(items), "added": added, "removed": removed}

    def delete_source(self, source: str) -> int:
        with self._lock:
            return self._db.execute("DELETE FROM deadlines WHERE source=?", (source,)).rowcount

    def rows(self, *, since: datetime | None = None, until: datetime | None = None) -> list[Deadline]:
        q, args = "SELECT * FROM deadlines WHERE 1=1", []
        if since is not None:
            q += " AND due_at >= ?"
            args.append(iso(since))
        if until is not None:
            q += " AND due_at <= ?"
            args.append(iso(until))
        q += " ORDER BY due_at, course, title"
        return [Deadline(uid=r["uid"], source=r["source"], course=r["course"], title=r["title"], type=r["type"],
                         due_at=parse_iso(r["due_at"]), url=r["url"], submitted=bool(r["submitted"]),
                         status=r["status"], scope=r["scope"], course_name=r["course_name"],
                         updated_at=r["updated_at"]) for r in self._db.execute(q, args)]

    def count(self, source: str | None = None) -> int:
        if source:
            return self._db.execute("SELECT COUNT(*) FROM deadlines WHERE source=?", (source,)).fetchone()[0]
        return self._db.execute("SELECT COUNT(*) FROM deadlines").fetchone()[0]

    # ---- done / notified / pushed
    def done_keys(self) -> set[str]:
        return {r["key"] for r in self._db.execute("SELECT key FROM done")}

    def set_done(self, key: str, done: bool) -> None:
        with self._lock:
            if done:
                self._db.execute("INSERT OR REPLACE INTO done(key,at) VALUES(?,?)", (key, iso(utcnow())))
            else:
                self._db.execute("DELETE FROM done WHERE key=?", (key,))

    def was_notified(self, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM notified WHERE key=?", (key,)).fetchone() is not None

    def mark_notified(self, key: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO notified(key,at) VALUES(?,?)", (key, iso(utcnow())))

    def was_pushed(self, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM pushed WHERE key=?", (key,)).fetchone() is not None

    def mark_pushed(self, key: str, ref: str = "") -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO pushed(key,at,ref) VALUES(?,?,?)", (key, iso(utcnow()), ref))

    def prune(self, older_than: timedelta = timedelta(days=60)) -> None:
        cut = iso(utcnow() - older_than)
        with self._lock:
            self._db.execute("DELETE FROM notified WHERE at < ?", (cut,))


# ------------------------------------------------------------------ merging

def merge(rows: list[Deadline], done: set[str] | None = None) -> list[dict[str, Any]]:
    """Group Brightspace+Gradescope duplicates: same course, same normalized title, due within 12 h (or one title
    containing the other). Gradescope wins for submitted status + link; the earliest due time is kept."""
    done = done or set()
    groups: list[list[Deadline]] = []
    for d in sorted(rows, key=lambda r: r.due_at):
        placed = False
        for g in groups:
            head = g[0]
            if head.course != d.course or abs(head.due_at - d.due_at) > DEDUPE_WINDOW:
                continue
            if any(x.source == d.source for x in g):
                continue  # never merge two items from the same source
            a, b = head.norm, d.norm
            if a and b and (a == b or (min(len(a), len(b)) >= 3 and (a in b or b in a))):
                g.append(d)
                placed = True
                break
        if not placed:
            groups.append([d])
    out = []
    for g in groups:
        gs = next((x for x in g if x.source == "gradescope"), None)
        bs = next((x for x in g if x.source == "brightspace"), None)
        primary = gs or g[0]
        key = dedupe_key(g[0])
        manual = key in done or any(x.uid in done for x in g)
        submitted = bool(gs and gs.submitted)
        out.append({
            "key": key,
            "uid": primary.uid,
            "uids": [x.uid for x in g],
            "sources": sorted({x.source for x in g}),
            "course": primary.course or (bs.course if bs else ""),
            "course_name": primary.course_name or (bs.course_name if bs else ""),
            "title": (bs or primary).title if not gs else gs.title,
            "type": (bs.type if bs and bs.type != "other" else primary.type),
            "due_at": iso(min(x.due_at for x in g)),
            "url": (gs.url if gs and gs.url else "") or (bs.url if bs else "") or primary.url,
            "links": [{"source": x.source, "url": x.url} for x in g if x.url],
            "submitted": submitted,
            "status": gs.status if gs else "",
            "done": submitted or manual,
            "manual_done": manual,
        })
    out.sort(key=lambda x: (x["due_at"], x["course"], x["title"]))
    return out


def dedupe_key(d: Deadline) -> str:
    return f"{d.course}|{d.norm}|{d.due_at.strftime('%Y-%m-%d')}"


__all__ = ["SchoolStore", "Deadline", "merge", "dedupe_key", "iso", "parse_iso", "utcnow", "DEFAULT_SETTINGS"]
