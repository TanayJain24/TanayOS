"""Papers store: research papers you've summarized/read, in data/papers.sqlite; PDFs in data/papers/<YYYY>/<MM>/.

Paper: {id, url, pdf_url, key, title, authors[], year, venue, tldr, summary_md, tags[], status, error, note,
        pdf_path, model, added_at, summarized_at, read_at, level}
- level: how technical the summary is (0 = beginner … 4 = expert), picked from how many papers on the same topics
  the user has already marked read (see papers.depth_for); NULL for summaries written before levels existed
- status: "summarizing" → "summarized" (→ "read" only when the user clicks Mark read) | "failed"
- key: "arxiv:<id>" | "doi:<doi>" | "url:<pdf url>" — one paper per key (re-adding returns the existing one)
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATUSES = ("summarizing", "summarized", "read", "failed")
MAX_NOTE = 500
MAX_TAGS = 8

_COLS = ("id", "url", "pdf_url", "key", "title", "authors", "year", "venue", "tldr", "summary_md", "tags", "status",
         "error", "note", "pdf_path", "model", "added_at", "summarized_at", "read_at", "level")
_JSON = ("authors", "tags")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def slugify(text: str, max_len: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:max_len].rstrip("-")) or "paper"


def clean_tags(tags: Any) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        t = re.sub(r"\s+", " ", str(t)).strip().lower()[:32]
        if t and t not in out:
            out.append(t)
    return out[:MAX_TAGS]


class PapersStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute(
                """CREATE TABLE IF NOT EXISTS papers (
                    id TEXT PRIMARY KEY, url TEXT NOT NULL, pdf_url TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL DEFAULT '', authors TEXT NOT NULL DEFAULT '[]', year INTEGER, venue TEXT,
                    tldr TEXT NOT NULL DEFAULT '', summary_md TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL, error TEXT, note TEXT NOT NULL DEFAULT '', pdf_path TEXT, model TEXT,
                    added_at TEXT NOT NULL, summarized_at TEXT, read_at TEXT)"""
            )
            if "level" not in {r[1] for r in self._db.execute("PRAGMA table_info(papers)")}:
                self._db.execute("ALTER TABLE papers ADD COLUMN level INTEGER")
            self._db.execute("CREATE INDEX IF NOT EXISTS papers_read_at ON papers(read_at)")
            self._db.execute(
                """CREATE TABLE IF NOT EXISTS paper_qa (
                    id TEXT PRIMARY KEY, paper_id TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
                    model TEXT, created_at TEXT NOT NULL)"""
            )
            self._db.execute("CREATE INDEX IF NOT EXISTS paper_qa_paper ON paper_qa(paper_id, created_at)")
            self._db.commit()

    @property
    def pdf_dir(self) -> Path:
        return self.path.parent / "papers"

    @staticmethod
    def _row(r: sqlite3.Row | None) -> dict[str, Any] | None:
        if r is None:
            return None
        d = dict(r)
        for k in _JSON:
            try:
                d[k] = json.loads(d[k] or "[]")
            except ValueError:
                d[k] = []
        return d

    def create(self, *, url: str, pdf_url: str, key: str) -> dict[str, Any]:
        pid = "pap_" + uuid.uuid4().hex[:10]
        with self._lock:
            self._db.execute(
                "INSERT INTO papers (id, url, pdf_url, key, status, added_at) VALUES (?, ?, ?, ?, 'summarizing', ?)",
                (pid, url, pdf_url, key, now_iso()),
            )
            self._db.commit()
        return self.get(pid)  # type: ignore[return-value]

    def get(self, pid: str) -> dict[str, Any] | None:
        with self._lock:
            return self._row(self._db.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone())

    def by_key(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            return self._row(self._db.execute("SELECT * FROM papers WHERE key = ?", (key,)).fetchone())

    def list(self, *, status: str | None = None, q: str | None = None, tag: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM papers", []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        # newest activity first: read date, else summary date, else added date
        sql += " ORDER BY COALESCE(read_at, summarized_at, added_at) DESC"
        with self._lock:
            rows = [self._row(r) for r in self._db.execute(sql, args).fetchall()]
        out = [r for r in rows if r is not None]
        if tag:
            t = tag.strip().lower()
            out = [r for r in out if t in r["tags"]]
        if q:
            words = [w for w in q.lower().split() if w]
            def hay(r):
                return " ".join([r["title"], " ".join(r["authors"]), r["tldr"], r["note"], " ".join(r["tags"]),
                                 r["venue"] or "", str(r["year"] or "")]).lower()
            out = [r for r in out if all(w in hay(r) for w in words)]
        return out

    def update(self, pid: str, **fields: Any) -> dict[str, Any] | None:
        bad = set(fields) - set(_COLS) - {"id"}
        if bad or "id" in fields:
            raise ValueError(f"unknown fields: {sorted(bad | ({'id'} & set(fields)))}")
        if "status" in fields and fields["status"] not in STATUSES:
            raise ValueError("bad status")
        if not fields:
            return self.get(pid)
        vals = [json.dumps(v) if k in _JSON else v for k, v in fields.items()]
        with self._lock:
            cur = self._db.execute(f"UPDATE papers SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                                   (*vals, pid))
            self._db.commit()
            if cur.rowcount == 0:
                return None
        return self.get(pid)

    def set_read(self, pid: str, read: bool) -> dict[str, Any] | None:
        p = self.get(pid)
        if p is None:
            return None
        if p["status"] not in ("summarized", "read"):
            raise ValueError("only summarized papers can be marked read")
        if read:
            return self.update(pid, status="read", read_at=p["read_at"] or now_iso())
        return self.update(pid, status="summarized", read_at=None)

    def read_counts(self, *, exclude: str | None = None) -> dict[str, int]:
        """{tag: number of papers with that tag the user has marked read}, optionally ignoring one paper."""
        with self._lock:
            rows = self._db.execute("SELECT id, tags FROM papers WHERE status = 'read'").fetchall()
        counts: dict[str, int] = {}
        for r in rows:
            if r["id"] == exclude:
                continue
            try:
                tags = json.loads(r["tags"] or "[]")
            except ValueError:
                continue
            for t in set(tags):
                counts[t] = counts.get(t, 0) + 1
        return counts

    def delete(self, pid: str) -> dict[str, Any] | None:
        p = self.get(pid)
        if p is None:
            return None
        with self._lock:
            self._db.execute("DELETE FROM papers WHERE id = ?", (pid,))
            self._db.execute("DELETE FROM paper_qa WHERE paper_id = ?", (pid,))
            self._db.commit()
        return p

    # ---- questions asked about a paper while reading it
    def add_qa(self, pid: str, question: str, answer: str, model: str | None) -> dict[str, Any]:
        item = {"id": "qa_" + uuid.uuid4().hex[:10], "paper_id": pid, "question": question, "answer": answer,
                "model": model, "created_at": now_iso()}
        with self._lock:
            self._db.execute("INSERT INTO paper_qa (id, paper_id, question, answer, model, created_at) "
                             "VALUES (:id, :paper_id, :question, :answer, :model, :created_at)", item)
            self._db.commit()
        return item

    def list_qa(self, pid: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM paper_qa WHERE paper_id = ? ORDER BY created_at, rowid",
                                    (pid,)).fetchall()
        return [dict(r) for r in rows]

    def delete_qa(self, pid: str, qid: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM paper_qa WHERE id = ? AND paper_id = ?", (qid, pid))
            self._db.commit()
            return cur.rowcount > 0

    def fail_interrupted(self) -> int:
        """On startup: anything still 'summarizing' was cut off by a restart."""
        with self._lock:
            # a re-summarize keeps its previous summary (and read status); a first summary becomes failed
            cur = self._db.execute(
                "UPDATE papers SET "
                "status = CASE WHEN summary_md != '' THEN (CASE WHEN read_at IS NULL THEN 'summarized' ELSE 'read' END)"
                " ELSE 'failed' END, "
                "error = CASE WHEN summary_md != '' THEN 'Re-summarize was interrupted by a TanayOS restart.'"
                " ELSE 'Interrupted by a TanayOS restart — click Retry.' END "
                "WHERE status = 'summarizing'")
            self._db.commit()
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._db.close()
