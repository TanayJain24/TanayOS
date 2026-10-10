"""Local Gmail triage cache: data/gmail_cache.sqlite.

Stores ONLY minimal metadata + triage results (never full bodies): message id, thread id, account, sender name/address,
subject, date, snippet (<= 200 chars, neutralized), Gmail label ids, triage label, one-line reason, due date,
needs_reply flag, plus local state (done/ignored, notified, digested). A `meta` table keeps settings and per-account
sync state (historyId, last poll); `contacts` keeps addresses the user has sent mail to (for importance heuristics).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

LABELS = ("needs_reply", "important", "fyi", "noise")
STATUSES = ("open", "done", "ignored")
NOTIFY_LEVELS = ("important", "needs_reply", "off")
SNIPPET_MAX = 200
RETENTION_DAYS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    thread_id TEXT NOT NULL DEFAULT '',
    from_name TEXT NOT NULL DEFAULT '',
    from_email TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    date TEXT,
    internal_ts INTEGER NOT NULL DEFAULT 0,
    snippet TEXT NOT NULL DEFAULT '',
    labels TEXT NOT NULL DEFAULT '[]',
    triage TEXT NOT NULL DEFAULT 'fyi',
    reason TEXT NOT NULL DEFAULT '',
    due TEXT,
    needs_reply INTEGER NOT NULL DEFAULT 0,
    high INTEGER NOT NULL DEFAULT 0,
    suspicious INTEGER NOT NULL DEFAULT 0,
    triaged_by TEXT NOT NULL DEFAULT 'rules',
    status TEXT NOT NULL DEFAULT 'open',
    notified INTEGER NOT NULL DEFAULT 0,
    digested INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_ts ON messages(internal_ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS contacts (account TEXT NOT NULL, email TEXT NOT NULL, PRIMARY KEY(account, email));
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "accounts": {},          # email -> bool (missing = included)
    "notify": "important",   # important (needs_reply + important) | needs_reply | off
    "digest": True,          # post "To reply" digests in the Inbox topic
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).astimezone(timezone.utc).isoformat()


class GmailStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.con = sqlite3.connect(str(self.path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        with self._lock:
            self.con.executescript(SCHEMA)
            self.con.commit()

    def close(self) -> None:
        with self._lock:
            self.con.close()

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self.con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def set_meta(self, key: str, value: Any) -> None:
        with self._lock:
            self.con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (key, json.dumps(value)))
            self.con.commit()

    # ------------------------------------------------------------------ settings
    def settings(self) -> dict[str, Any]:
        raw = self.get_meta("settings", {}) or {}
        out = json.loads(json.dumps(DEFAULT_SETTINGS))
        if isinstance(raw.get("accounts"), dict):
            out["accounts"] = {str(k): bool(v) for k, v in raw["accounts"].items()}
        if raw.get("notify") in NOTIFY_LEVELS:
            out["notify"] = raw["notify"]
        if isinstance(raw.get("digest"), bool):
            out["digest"] = raw["digest"]
        return out

    def update_settings(self, *, accounts: dict[str, bool] | None = None, notify: str | None = None,
                        digest: bool | None = None) -> dict[str, Any]:
        if notify is not None and notify not in NOTIFY_LEVELS:
            raise ValueError(f"notify must be one of {', '.join(NOTIFY_LEVELS)}")
        cur = self.settings()
        if accounts:
            cur["accounts"].update({str(k): bool(v) for k, v in accounts.items()})
        if notify is not None:
            cur["notify"] = notify
        if digest is not None:
            cur["digest"] = bool(digest)
        self.set_meta("settings", cur)
        return cur

    def account_included(self, email: str) -> bool:
        return self.settings()["accounts"].get(email, True)

    # ------------------------------------------------------------------ per-account sync state
    def account_state(self, email: str) -> dict[str, Any]:
        return dict(self.get_meta(f"account:{email}", {}) or {})

    def update_account_state(self, email: str, **kw: Any) -> dict[str, Any]:
        st = self.account_state(email)
        st.update(kw)
        self.set_meta(f"account:{email}", st)
        return st

    # ------------------------------------------------------------------ contacts
    def set_contacts(self, account: str, emails: set[str]) -> None:
        with self._lock:
            self.con.execute("DELETE FROM contacts WHERE account=?", (account,))
            self.con.executemany("INSERT OR IGNORE INTO contacts(account,email) VALUES (?,?)",
                                 [(account, e.lower()) for e in emails if e])
            self.con.commit()

    def contacts(self, account: str | None = None) -> set[str]:
        with self._lock:
            if account:
                rows = self.con.execute("SELECT email FROM contacts WHERE account=?", (account,)).fetchall()
            else:
                rows = self.con.execute("SELECT email FROM contacts").fetchall()
        return {r["email"] for r in rows}

    # ------------------------------------------------------------------ messages
    def has(self, msg_id: str) -> bool:
        with self._lock:
            return self.con.execute("SELECT 1 FROM messages WHERE id=?", (msg_id,)).fetchone() is not None

    def upsert(self, m: dict[str, Any]) -> None:
        """Insert or update one triaged message (metadata only). Local state (status/notified/digested) is kept."""
        ts = _iso()
        row = {
            "id": m["id"], "account": m["account"], "thread_id": m.get("thread_id") or "",
            "from_name": m.get("from_name") or "", "from_email": (m.get("from_email") or "").lower(),
            "subject": m.get("subject") or "", "date": m.get("date"), "internal_ts": int(m.get("internal_ts") or 0),
            "snippet": (m.get("snippet") or "")[:SNIPPET_MAX], "labels": json.dumps(list(m.get("labels") or [])),
            "triage": m.get("triage") if m.get("triage") in LABELS else "fyi", "reason": m.get("reason") or "",
            "due": m.get("due"), "needs_reply": int(bool(m.get("needs_reply"))), "high": int(bool(m.get("high"))),
            "suspicious": int(bool(m.get("suspicious"))), "triaged_by": m.get("triaged_by") or "rules",
        }
        with self._lock:
            exists = self.con.execute("SELECT 1 FROM messages WHERE id=?", (row["id"],)).fetchone()
            if exists:
                sets = ", ".join(f"{k}=:{k}" for k in row if k != "id")
                self.con.execute(f"UPDATE messages SET {sets}, updated_at=:u WHERE id=:id", {**row, "u": ts})
            else:
                row.update(status="open", notified=int(bool(m.get("notified"))),
                           digested=int(bool(m.get("digested"))), created_at=ts, updated_at=ts)
                cols = ", ".join(row)
                self.con.execute(f"INSERT INTO messages({cols}) VALUES ({', '.join(':' + k for k in row)})", row)
            self.con.commit()

    @staticmethod
    def _dict(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        try:
            d["labels"] = json.loads(d.get("labels") or "[]")
        except ValueError:
            d["labels"] = []
        for k in ("needs_reply", "high", "suspicious", "notified", "digested"):
            d[k] = bool(d.get(k))
        return d

    def get(self, msg_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.con.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
        return self._dict(r) if r else None

    def list(self, *, labels: list[str] | None = None, status: str | None = "open", account: str | None = None,
             sender: str | None = None, query: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM messages WHERE 1=1", []
        if labels:
            sql += f" AND triage IN ({','.join('?' * len(labels))})"
            params += list(labels)
        if status and status != "all":
            sql += " AND status=?"
            params.append(status)
        if account:
            sql += " AND account=?"
            params.append(account)
        if sender:
            like = f"%{sender.lower()}%"
            sql += " AND (lower(from_name) LIKE ? OR lower(from_email) LIKE ?)"
            params += [like, like]
        if query:
            like = f"%{query.lower()}%"
            sql += " AND (lower(subject) LIKE ? OR lower(from_name) LIKE ? OR lower(from_email) LIKE ?)"
            params += [like, like, like]
        sql += " ORDER BY internal_ts DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self.con.execute(sql, params).fetchall()
        return [self._dict(r) for r in rows]

    def set_status(self, msg_id: str, status: str) -> dict[str, Any] | None:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        with self._lock:
            self.con.execute("UPDATE messages SET status=?, updated_at=? WHERE id=?", (status, _iso(), msg_id))
            self.con.commit()
        return self.get(msg_id)

    def mark(self, ids: list[str], *, notified: bool | None = None, digested: bool | None = None) -> None:
        if not ids:
            return
        sets = []
        if notified is not None:
            sets.append(f"notified={int(notified)}")
        if digested is not None:
            sets.append(f"digested={int(digested)}")
        if not sets:
            return
        with self._lock:
            self.con.execute(f"UPDATE messages SET {', '.join(sets)} WHERE id IN ({','.join('?' * len(ids))})", ids)
            self.con.commit()

    def pending(self, *, labels: list[str], field: str) -> list[dict[str, Any]]:
        """Open messages with one of `labels` whose `field` (notified|digested) is still 0."""
        assert field in ("notified", "digested")
        with self._lock:
            rows = self.con.execute(
                f"SELECT * FROM messages WHERE status='open' AND {field}=0 AND triage IN ({','.join('?' * len(labels))})"
                " ORDER BY internal_ts DESC", labels).fetchall()
        return [self._dict(r) for r in rows]

    def counts(self) -> dict[str, int]:
        out = {k: 0 for k in LABELS}
        with self._lock:
            for r in self.con.execute("SELECT triage, COUNT(*) AS n FROM messages WHERE status='open' GROUP BY triage"):
                out[r["triage"]] = r["n"]
        return out

    def prune(self, days: int = RETENTION_DAYS) -> int:
        cutoff = int((utcnow() - timedelta(days=days)).timestamp() * 1000)
        with self._lock:
            n = self.con.execute("DELETE FROM messages WHERE internal_ts < ? AND internal_ts > 0", (cutoff,)).rowcount
            self.con.commit()
        return n


_stores: dict[str, GmailStore] = {}
_stores_lock = threading.Lock()


def store_for(data_dir: Path | str) -> GmailStore:
    path = Path(data_dir) / "gmail_cache.sqlite"
    key = str(path)
    with _stores_lock:
        st = _stores.get(key)
        if st is None or not path.exists():
            st = _stores[key] = GmailStore(path)
        return st
