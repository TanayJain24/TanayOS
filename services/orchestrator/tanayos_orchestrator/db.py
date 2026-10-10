"""SQLite persistence (plain sqlite3, one connection guarded by a lock — this is a single-user local app).

JSON fields are stored as text. Datetimes are ISO-8601 UTC strings.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from tanayos_core.models import (
    Agent,
    ChatMessage,
    Event,
    ProjectConfig,
    ProjectStatus,
    Task,
    UsageRecord,
    now,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    config TEXT NOT NULL,              -- ProjectConfig JSON (from projects/<id>.yaml)
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    description TEXT NOT NULL DEFAULT '',
    description_override INTEGER NOT NULL DEFAULT 0,
    last_activity TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    project_id TEXT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 2,
    assigned_agent TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    related_files TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS tasks_project ON tasks(project_id);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    project_id TEXT,
    task_id TEXT,
    status TEXT NOT NULL,
    data TEXT NOT NULL,                -- full Agent JSON snapshot
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS agents_project ON agents(project_id);
CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    data TEXT NOT NULL                 -- full ChatMessage JSON
);
CREATE INDEX IF NOT EXISTS chat_conv ON chat_messages(conversation_id, created_at);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New chat',
    titled INTEGER NOT NULL DEFAULT 0,  -- 1 once auto-titled from the first message or renamed
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_origins (  -- which conversation started a task / agent
    ref_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS topics (  -- user-created custom topics (projects + "general" are implicit)
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    color TEXT,
    created_at TEXT NOT NULL,
    parent TEXT,                       -- subtopics: the group topic they're filed under (e.g. "classes")
    kind TEXT NOT NULL DEFAULT 'custom'  -- 'custom' | 'class' (a subtopic with its one chat) | 'group' (a folder, no chat)
);
CREATE TABLE IF NOT EXISTS conversation_aliases (  -- old conversation id -> the canonical topic chat it was merged into
    old_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    ts TEXT NOT NULL,
    project_id TEXT,
    agent_id TEXT,
    task_id TEXT,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS events_project ON events(project_id, ts);
CREATE TABLE IF NOT EXISTS usage_records (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    kind TEXT NOT NULL,
    project_id TEXT,
    task_id TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL,
    latency_ms INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS usage_ts ON usage_records(created_at);
CREATE TABLE IF NOT EXISTS relations (
    src_type TEXT NOT NULL,
    src_id TEXT NOT NULL,
    rel TEXT NOT NULL,
    dst_type TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    UNIQUE(src_type, src_id, rel, dst_type, dst_id)
);
CREATE INDEX IF NOT EXISTS rel_src ON relations(src_type, src_id);
CREATE INDEX IF NOT EXISTS rel_dst ON relations(dst_type, dst_id);
"""

NEW_CHAT_TITLE = "New chat"
GENERAL_TOPIC = "general"
CUSTOM_TOPIC_PREFIX = "topic-"
TOPICS_MIGRATION = "topics_v1"
ONE_CHAT_MIGRATION = "one_chat_per_topic_v1"
TOPIC_PARENTS_MIGRATION = "topic_parents_v1"
GROUP_KIND = "group"
CANONICAL_PREFIX = "chat-"
GENERAL_TITLE = "General"
LEGACY_DEFAULT = "default"
ACTIVE_AGENT_STATUSES = ("QUEUED", "STARTING", "RUNNING", "WAITING")
OPEN_TASK_STATUSES = ("TODO", "IN_PROGRESS", "BLOCKED", "WAITING")


def canonical_chat_id(topic: str | None) -> str:
    """The single chat of a topic: `chat-<topic-id>` (docs/CONTRACTS.md "One chat per topic")."""
    return CANONICAL_PREFIX + (topic or GENERAL_TOPIC)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            self._migrate()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # ---- migrations ----
    def _columns(self, table: str) -> set[str]:
        return {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}

    def _migrate(self) -> None:
        self._migrate_topic_parents()
        self._migrate_topics()
        self._migrate_one_chat()

    def _migrate_topic_parents(self) -> None:
        """Idempotent: topics gain `parent` + `kind` (subtopics such as classes under the "Classes" group). Older DBs
        are copied to `<db>.bak-topicparents-<ts>` before the ALTER; fresh DBs already have the columns."""
        cols = self._columns("topics")
        missing = [c for c in ("parent", "kind") if c not in cols]
        if missing:
            self._backup("topicparents")
            if "parent" in missing:
                self.conn.execute("ALTER TABLE topics ADD COLUMN parent TEXT")
            if "kind" in missing:
                self.conn.execute("ALTER TABLE topics ADD COLUMN kind TEXT NOT NULL DEFAULT 'custom'")
        self.conn.execute("CREATE INDEX IF NOT EXISTS topics_parent ON topics(parent)")
        if not self.conn.execute("SELECT 1 FROM meta WHERE key=?", (TOPIC_PARENTS_MIGRATION,)).fetchone():
            self.conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (TOPIC_PARENTS_MIGRATION, iso(now())))

    def _migrate_topics(self) -> None:
        """Idempotent: add conversations.topic / auto_created, then (once, recorded in `meta`) file every existing
        conversation under the project most of its routed user messages targeted (ties / none -> general)."""
        cols = self._columns("conversations")
        if "topic" not in cols:
            self.conn.execute(f"ALTER TABLE conversations ADD COLUMN topic TEXT NOT NULL DEFAULT '{GENERAL_TOPIC}'")
        if "auto_created" not in cols:  # 1 = created by auto-filing (removed again if an Undo empties it)
            self.conn.execute("ALTER TABLE conversations ADD COLUMN auto_created INTEGER NOT NULL DEFAULT 0")
        self.conn.execute("CREATE INDEX IF NOT EXISTS conv_topic ON conversations(topic, updated_at)")
        if self.conn.execute("SELECT 1 FROM meta WHERE key=?", (TOPICS_MIGRATION,)).fetchone():
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_conversation_rows()
            known = {r["id"] for r in self.conn.execute("SELECT id FROM projects").fetchall()}
            votes: dict[str, dict[str, int]] = {}
            for r in self.conn.execute("SELECT conversation_id, data FROM chat_messages WHERE role='user'"):
                try:
                    route = (json.loads(r["data"]) or {}).get("route") or {}
                except (TypeError, ValueError):
                    continue
                pid = route.get("project") if isinstance(route, dict) else None
                if not pid or (known and pid not in known):
                    continue
                v = votes.setdefault(r["conversation_id"], {})
                v[pid] = v.get(pid, 0) + 1
            for conv, v in votes.items():
                ranked = sorted(v.items(), key=lambda kv: -kv[1])
                if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
                    continue  # tie -> stays general
                self.conn.execute("UPDATE conversations SET topic=? WHERE id=? AND topic=?",
                                  (ranked[0][0], conv, GENERAL_TOPIC))
            self.conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (TOPICS_MIGRATION, iso(now())))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def _migrate_one_chat(self) -> None:
        """Once (recorded in `meta`): merge every topic's conversations into its canonical chat `chat-<topic>`.
        Messages keep their created_at (so order is preserved), chat_origins follow, emptied conversations are
        deleted and their ids recorded in `conversation_aliases` (old clients keep working). Safe to re-run."""
        if self.conn.execute("SELECT 1 FROM meta WHERE key=?", (ONE_CHAT_MIGRATION,)).fetchone():
            return
        self._ensure_conversation_rows()
        stray = self.conn.execute(
            "SELECT COUNT(*) FROM conversations WHERE id != ? || COALESCE(topic, ?)",
            (CANONICAL_PREFIX, GENERAL_TOPIC)).fetchone()[0]
        if stray:
            self._backup("onechat")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._merge_into_canonical()
            self.conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (ONE_CHAT_MIGRATION, iso(now())))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def _backup(self, tag: str) -> Path | None:
        """Copy the DB next to itself (`<name>.bak-<tag>-<ts>`) before a data migration. Best effort."""
        if str(self.path) in ("", ":memory:"):
            return None
        dest = self.path.with_name(f"{self.path.name}.bak-{tag}-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
        try:
            if dest.exists():
                return dest
            target = sqlite3.connect(str(dest))
            try:
                self.conn.backup(target)
            finally:
                target.close()
            return dest
        except Exception:  # never block startup on a backup
            return None

    def _merge_into_canonical(self) -> dict[str, dict[str, Any]]:
        """Inside a transaction. Returns {topic: {canonical, merged: [old ids], messages}} (for reports/tests)."""
        report: dict[str, dict[str, Any]] = {}
        convs = self.conn.execute(
            "SELECT id, topic, created_at, updated_at FROM conversations ORDER BY created_at, rowid").fetchall()
        by_topic: dict[str, list[sqlite3.Row]] = {}
        for c in convs:
            by_topic.setdefault(c["topic"] or GENERAL_TOPIC, []).append(c)
        ts = iso(now())
        for topic, rows in by_topic.items():
            canon = canonical_chat_id(topic)
            created = min(r["created_at"] for r in rows)
            updated = max(r["updated_at"] for r in rows)
            self.conn.execute(
                "INSERT OR IGNORE INTO conversations(id,title,titled,created_at,updated_at,topic,auto_created)"
                " VALUES (?,?,1,?,?,?,0)", (canon, self.topic_title(topic), created, updated, topic))
            self.conn.execute(
                "UPDATE conversations SET title=?, titled=1, auto_created=0, topic=?,"
                " created_at=MIN(created_at, ?), updated_at=MAX(updated_at, ?) WHERE id=?",
                (self.topic_title(topic), topic, created, updated, canon))
            merged = []
            for r in rows:
                old = r["id"]
                if old == canon:
                    continue
                for m in self.conn.execute("SELECT id, data FROM chat_messages WHERE conversation_id=?",
                                           (old,)).fetchall():
                    try:
                        data = json.loads(m["data"])
                        data["conversation_id"] = canon
                        data_s = json.dumps(data)
                    except (TypeError, ValueError, AttributeError):
                        data_s = m["data"]
                    self.conn.execute("UPDATE chat_messages SET conversation_id=?, data=? WHERE id=?",
                                      (canon, data_s, m["id"]))
                self.conn.execute("UPDATE chat_origins SET conversation_id=? WHERE conversation_id=?", (canon, old))
                self.conn.execute("UPDATE conversation_aliases SET conversation_id=? WHERE conversation_id=?",
                                  (canon, old))
                self.conn.execute("INSERT OR REPLACE INTO conversation_aliases(old_id,conversation_id,created_at)"
                                  " VALUES (?,?,?)", (old, canon, ts))
                self.conn.execute("DELETE FROM conversations WHERE id=?", (old,))
                merged.append(old)
            n = self.conn.execute("SELECT COUNT(*) FROM chat_messages WHERE conversation_id=?", (canon,)).fetchone()[0]
            report[topic] = {"canonical": canon, "merged": merged, "messages": n}
        return report

    # ---- low level ----
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, tuple(params)).fetchall()

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, tuple(params)).fetchone()

    # ---- projects ----
    def upsert_project_config(self, cfg: ProjectConfig) -> None:
        ts = iso(now())
        row = self.one("SELECT description_override FROM projects WHERE id=?", (cfg.id,))
        cfg_json = cfg.model_dump_json()
        if row is None:
            self.execute(
                "INSERT INTO projects(id,name,path,config,status,description,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (cfg.id, cfg.name, cfg.path, cfg_json, ProjectStatus.ACTIVE.value, cfg.description, ts, ts),
            )
        elif row["description_override"]:
            self.execute(
                "UPDATE projects SET name=?, path=?, config=?, updated_at=? WHERE id=?",
                (cfg.name, cfg.path, cfg_json, ts, cfg.id),
            )
        else:
            self.execute(
                "UPDATE projects SET name=?, path=?, config=?, description=?, updated_at=? WHERE id=?",
                (cfg.name, cfg.path, cfg_json, cfg.description, ts, cfg.id),
            )
        self.execute("UPDATE conversations SET title=? WHERE id=? AND title != ?",
                     (cfg.name, canonical_chat_id(cfg.id), cfg.name))

    def project_rows(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM projects ORDER BY name COLLATE NOCASE")

    def project_row(self, project_id: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM projects WHERE id=?", (project_id,))

    def update_project(self, project_id: str, *, status: str | None = None, description: str | None = None) -> None:
        ts = iso(now())
        if status is not None:
            self.execute("UPDATE projects SET status=?, updated_at=? WHERE id=?", (status, ts, project_id))
        if description is not None:
            self.execute(
                "UPDATE projects SET description=?, description_override=1, updated_at=? WHERE id=?",
                (description, ts, project_id),
            )

    def touch_project(self, project_id: str, ts: datetime | None = None) -> None:
        self.execute(
            "UPDATE projects SET last_activity=? WHERE id=? AND (last_activity IS NULL OR last_activity < ?)",
            (iso(ts or now()), project_id, iso(ts or now())),
        )

    # ---- tasks ----
    def save_task(self, t: Task) -> None:
        self.execute(
            "INSERT OR REPLACE INTO tasks(id,project_id,title,description,status,priority,assigned_agent,"
            "created_at,completed_at,related_files) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                t.id, t.project_id, t.title, t.description, t.status.value, t.priority, t.assigned_agent,
                iso(t.created_at), iso(t.completed_at), json.dumps(t.related_files),
            ),
        )

    @staticmethod
    def _task(row: sqlite3.Row) -> Task:
        return Task(
            id=row["id"], project_id=row["project_id"], title=row["title"], description=row["description"],
            status=row["status"], priority=row["priority"], assigned_agent=row["assigned_agent"],
            created_at=row["created_at"], completed_at=row["completed_at"],
            related_files=json.loads(row["related_files"] or "[]"),
        )

    def get_task(self, task_id: str) -> Task | None:
        row = self.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        return self._task(row) if row else None

    def list_tasks(self, project_id: str | None = None, status: str | None = None, limit: int = 500) -> list[Task]:
        sql, params = "SELECT * FROM tasks WHERE 1=1", []
        if project_id:
            sql += " AND project_id=?"
            params.append(project_id)
        if status:
            statuses = [s.strip().upper() for s in status.split(",") if s.strip()]
            sql += f" AND status IN ({','.join('?' * len(statuses))})"
            params.extend(statuses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [self._task(r) for r in self.query(sql, params)]

    def count_open_tasks(self) -> dict[str, int]:
        rows = self.query(
            f"SELECT project_id, COUNT(*) n FROM tasks WHERE status IN ({','.join('?' * len(OPEN_TASK_STATUSES))})"
            " GROUP BY project_id",
            OPEN_TASK_STATUSES,
        )
        return {r["project_id"]: r["n"] for r in rows}

    # ---- agents ----
    def save_agent(self, a: Agent) -> None:
        self.execute(
            "INSERT OR REPLACE INTO agents(id,project_id,task_id,status,data,updated_at) VALUES (?,?,?,?,?,?)",
            (a.id, a.project_id, a.task_id, a.status.value, a.model_dump_json(), iso(now())),
        )

    def get_agent(self, agent_id: str) -> Agent | None:
        row = self.one("SELECT data FROM agents WHERE id=?", (agent_id,))
        return Agent.model_validate_json(row["data"]) if row else None

    def list_agents(self, project_id: str | None = None, limit: int = 500) -> list[Agent]:
        sql, params = "SELECT data FROM agents", []
        if project_id:
            sql += " WHERE project_id=?"
            params.append(project_id)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        return [Agent.model_validate_json(r["data"]) for r in self.query(sql, params)]

    # ---- chat ----
    def save_chat(self, m: ChatMessage) -> None:
        ts = iso(m.created_at)
        with self._lock:
            self.execute(
                "INSERT OR REPLACE INTO chat_messages(id,conversation_id,role,content,created_at,data) VALUES (?,?,?,?,?,?)",
                (m.id, m.conversation_id, m.role, m.content, ts, m.model_dump_json()),
            )
            self.execute(
                "INSERT OR IGNORE INTO conversations(id,title,titled,created_at,updated_at) VALUES (?,?,0,?,?)",
                (m.conversation_id, NEW_CHAT_TITLE, ts, ts),
            )
            self.execute("UPDATE conversations SET updated_at=? WHERE id=? AND updated_at < ?",
                         (ts, m.conversation_id, ts))

    # ---- conversations ----
    def _conversation_dict(self, row: sqlite3.Row, count: int) -> dict[str, Any]:
        topic = row["topic"] or GENERAL_TOPIC
        return {"id": row["id"], "title": row["title"], "created_at": row["created_at"],
                "updated_at": row["updated_at"], "message_count": count,
                "topic": topic, "canonical": row["id"] == canonical_chat_id(topic)}

    # ---- one chat per topic ----
    def topic_title(self, topic: str | None) -> str:
        """General / the project's name / the custom topic's title (falls back to the id)."""
        topic = topic or GENERAL_TOPIC
        if topic == GENERAL_TOPIC:
            return GENERAL_TITLE
        row = self.one("SELECT title FROM topics WHERE id=?", (topic,))
        if row is not None:
            return row["title"]
        row = self.one("SELECT name FROM projects WHERE id=?", (topic,))
        return row["name"] if row is not None else topic

    def is_canonical(self, conversation_id: str) -> bool:
        row = self.one("SELECT topic FROM conversations WHERE id=?", (conversation_id,))
        return row is not None and conversation_id == canonical_chat_id(row["topic"])

    def ensure_topic_chat(self, topic: str | None, title: str | None = None) -> str:
        """Create the topic's canonical chat if missing (title = the topic title); returns its id."""
        topic = topic or GENERAL_TOPIC
        cid = canonical_chat_id(topic)
        ts = iso(now())
        self.execute("INSERT OR IGNORE INTO conversations(id,title,titled,created_at,updated_at,topic,auto_created)"
                     " VALUES (?,?,1,?,?,?,0)", (cid, title or self.topic_title(topic), ts, ts, topic))
        return cid

    def alias_target(self, conversation_id: str) -> str | None:
        row = self.one("SELECT conversation_id FROM conversation_aliases WHERE old_id=?", (conversation_id,))
        return row["conversation_id"] if row is not None else None

    def resolve_conversation(self, conversation_id: str | None) -> str | None:
        """Old ids merged away by the one-chat migration -> their topic's canonical chat; the legacy "default"
        (when nothing else claims it) -> chat-general; an existing conversation -> itself; unknown -> None."""
        cid = (conversation_id or "").strip() or LEGACY_DEFAULT
        target = self.alias_target(cid)
        if target is not None:
            return target
        if self.one("SELECT 1 FROM conversations WHERE id=?", (cid,)) is not None:
            return cid
        if cid == LEGACY_DEFAULT and not self.one("SELECT 1 FROM chat_messages WHERE conversation_id=?", (cid,)):
            return self.ensure_topic_chat(GENERAL_TOPIC)
        return None

    def clear_conversation(self, conversation_id: str) -> int:
        """Delete a chat's messages but keep the chat (canonical chats can't be deleted). Returns how many."""
        with self._lock:
            n = self.execute("DELETE FROM chat_messages WHERE conversation_id=?", (conversation_id,)).rowcount
            self.execute("UPDATE conversations SET updated_at=? WHERE id=?", (iso(now()), conversation_id))
        return n

    def chat_page(self, conversation_id: str, limit: int = 50,
                  before: str | None = None) -> tuple[list[ChatMessage], bool]:
        """Up to `limit` messages before `before` (a message id, or an ISO timestamp), oldest first, plus whether
        older ones exist. No `before` -> the newest page."""
        sql, params = "SELECT data FROM chat_messages WHERE conversation_id=?", [conversation_id]
        if before:
            ref = self.one("SELECT created_at, rowid FROM chat_messages WHERE id=?", (before,))
            if ref is not None:
                sql += " AND (created_at < ? OR (created_at = ? AND rowid < ?))"
                params += [ref["created_at"], ref["created_at"], ref["rowid"]]
            else:
                raw = before.strip().replace("Z", "+00:00")
                dt = None
                for cand in (raw, raw[:19] + raw[19:].replace(" ", "+")):  # a "+" decoded to " " in a query string
                    try:
                        dt = datetime.fromisoformat(cand)
                        break
                    except ValueError:
                        continue
                if dt is None:
                    raise ValueError(f"before must be a message id or an ISO timestamp, got {before!r}")
                sql += " AND created_at < ?"
                params.append(iso(dt))
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(limit + 1)
        rows = self.query(sql, params)
        has_more = len(rows) > limit
        return [ChatMessage.model_validate_json(r["data"]) for r in reversed(rows[:limit])], has_more

    def create_conversation(self, conversation_id: str, title: str = NEW_CHAT_TITLE, topic: str = GENERAL_TOPIC,
                            *, auto_created: bool = False) -> dict[str, Any]:
        ts = iso(now())
        self.execute(
            "INSERT OR IGNORE INTO conversations(id,title,titled,created_at,updated_at,topic,auto_created)"
            " VALUES (?,?,?,?,?,?,?)",
            (conversation_id, title, 0 if title == NEW_CHAT_TITLE else 1, ts, ts, topic or GENERAL_TOPIC,
             1 if auto_created else 0))
        return self.get_conversation(conversation_id)  # type: ignore[return-value]

    def _ensure_conversation_rows(self) -> None:
        """Back-compat: conversations that only exist as chat_messages (e.g. "default") get a row."""
        self.execute(
            "INSERT OR IGNORE INTO conversations(id,title,titled,created_at,updated_at) "
            "SELECT conversation_id, ?, 0, MIN(created_at), MAX(created_at) FROM chat_messages GROUP BY conversation_id",
            (NEW_CHAT_TITLE,),
        )

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        self._ensure_conversation_rows()
        row = self.one("SELECT * FROM conversations WHERE id=?", (conversation_id,))
        if row is None:
            return None
        n = self.one("SELECT COUNT(*) AS n FROM chat_messages WHERE conversation_id=?", (conversation_id,))["n"]
        return self._conversation_dict(row, n)

    def list_conversations(self, limit: int = 200, topic: str | None = None) -> list[dict[str, Any]]:
        self._ensure_conversation_rows()
        counts = {r["conversation_id"]: r["n"] for r in self.query(
            "SELECT conversation_id, COUNT(*) AS n FROM chat_messages GROUP BY conversation_id")}
        if topic:
            rows = self.query("SELECT * FROM conversations WHERE topic=? ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                              (topic, limit))
        else:
            rows = self.query("SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC LIMIT ?", (limit,))
        return [self._conversation_dict(r, counts.get(r["id"], 0)) for r in rows]

    def conversation_topic(self, conversation_id: str) -> str:
        row = self.one("SELECT topic FROM conversations WHERE id=?", (conversation_id,))
        return (row["topic"] if row is not None else None) or GENERAL_TOPIC

    def latest_conversation_in_topic(self, topic: str, exclude: str | None = None) -> str | None:  # legacy
        row = self.one("SELECT id FROM conversations WHERE topic=? AND id IS NOT ? ORDER BY updated_at DESC, rowid DESC"
                       " LIMIT 1", (topic, exclude))
        return row["id"] if row is not None else None

    def set_conversation_topic(self, conversation_id: str, topic: str) -> dict[str, Any] | None:
        if self.get_conversation(conversation_id) is None:
            return None
        self.execute("UPDATE conversations SET topic=? WHERE id=?", (topic or GENERAL_TOPIC, conversation_id))
        return self.get_conversation(conversation_id)

    def move_messages(self, message_ids: list[str], to_conversation_id: str) -> tuple[int, list[str]]:
        """Re-file messages into another conversation (POST /chat/move). Returns (moved, removed_conversation_ids):
        a chat that auto-filing created and that is now empty (an Undo) is removed again."""
        ids = [i for i in dict.fromkeys(message_ids) if i]
        if not ids:
            return 0, []
        moved, sources = 0, set()
        with self._lock:
            ph = ",".join("?" * len(ids))
            rows = self.query(f"SELECT id, conversation_id, created_at, data FROM chat_messages WHERE id IN ({ph})", ids)
            latest = None
            for r in rows:
                if r["conversation_id"] == to_conversation_id:
                    continue
                try:
                    data = json.loads(r["data"])
                    data["conversation_id"] = to_conversation_id
                    data_s = json.dumps(data)
                except (TypeError, ValueError):
                    data, data_s = {}, r["data"]
                agent_id = data.get("agent_id") if isinstance(data, dict) else None
                if agent_id:  # summaries for a run this message started follow the message
                    arow = self.one("SELECT task_id FROM agents WHERE id=?", (agent_id,))
                    refs = [agent_id] + ([arow["task_id"]] if arow is not None and arow["task_id"] else [])
                    for ref in refs:
                        self.execute("UPDATE chat_origins SET conversation_id=? WHERE ref_id=? AND conversation_id=?",
                                     (to_conversation_id, ref, r["conversation_id"]))
                self.execute("UPDATE chat_messages SET conversation_id=?, data=? WHERE id=?",
                             (to_conversation_id, data_s, r["id"]))
                sources.add(r["conversation_id"])
                moved += 1
                latest = max(latest or r["created_at"], r["created_at"])
            if latest:
                self.execute("UPDATE conversations SET updated_at=? WHERE id=? AND updated_at < ?",
                             (latest, to_conversation_id, latest))
            removed = []
            for src in sources:
                left = self.one("SELECT COUNT(*) AS n FROM chat_messages WHERE conversation_id=?", (src,))["n"]
                row = self.one("SELECT auto_created FROM conversations WHERE id=?", (src,))
                if left == 0 and row is not None and row["auto_created"]:
                    self.execute("DELETE FROM conversations WHERE id=?", (src,))
                    self.execute("UPDATE chat_origins SET conversation_id=? WHERE conversation_id=?",
                                 (to_conversation_id, src))
                    removed.append(src)
        return moved, removed

    # ---- topics ----
    # Group topics (kind "group", e.g. "classes") are folders: they have no chat and aren't listed as custom topics.
    # Their subtopics (kind "class", parent "classes") are ordinary topics with exactly one chat each.
    def custom_topics(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM topics WHERE kind != ? ORDER BY created_at, rowid", (GROUP_KIND,))

    def custom_topic(self, topic_id: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM topics WHERE id=? AND kind != ?", (topic_id, GROUP_KIND))

    def topic_row(self, topic_id: str) -> sqlite3.Row | None:
        """Any stored topic, groups included."""
        return self.one("SELECT * FROM topics WHERE id=?", (topic_id,))

    def child_topics(self, parent: str) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM topics WHERE parent=? ORDER BY title COLLATE NOCASE, rowid", (parent,))

    def create_topic(self, topic_id: str, title: str, color: str | None = None, *, parent: str | None = None,
                     kind: str = "custom") -> sqlite3.Row:
        self.execute("INSERT INTO topics(id,title,color,created_at,parent,kind) VALUES (?,?,?,?,?,?)",
                     (topic_id, title, color, iso(now()), parent, kind))
        return self.topic_row(topic_id)  # type: ignore[return-value]

    def ensure_group_topic(self, topic_id: str, title: str) -> sqlite3.Row:
        """A folder topic (no chat). Idempotent."""
        self.execute("INSERT OR IGNORE INTO topics(id,title,color,created_at,parent,kind) VALUES (?,?,NULL,?,NULL,?)",
                     (topic_id, title, iso(now()), GROUP_KIND))
        return self.topic_row(topic_id)  # type: ignore[return-value]

    def rename_topic(self, topic_id: str, title: str) -> sqlite3.Row | None:
        with self._lock:
            self.execute("UPDATE topics SET title=? WHERE id=?", (title, topic_id))
            self.execute("UPDATE conversations SET title=?, titled=1 WHERE id=?", (title, canonical_chat_id(topic_id)))
        return self.custom_topic(topic_id)

    def delete_topic(self, topic_id: str) -> dict[str, int]:
        """Delete a custom topic together with its chat(s) and their messages (the UI confirms first).
        Returns {"conversations": n, "messages": n}."""
        with self._lock:
            ids = [r["id"] for r in self.query("SELECT id FROM conversations WHERE topic=?", (topic_id,))]
            msgs = 0
            for cid in ids:
                msgs += self.execute("DELETE FROM chat_messages WHERE conversation_id=?", (cid,)).rowcount
                self.execute("DELETE FROM chat_origins WHERE conversation_id=?", (cid,))
                self.execute("DELETE FROM conversation_aliases WHERE conversation_id=?", (cid,))
            self.execute("DELETE FROM conversations WHERE topic=?", (topic_id,))
            self.execute("DELETE FROM topics WHERE id=?", (topic_id,))
        return {"conversations": len(ids), "messages": msgs}

    def topic_stats(self) -> dict[str, dict[str, Any]]:
        """{topic: {conversation_count, updated_at, message_count, last_message_at}}"""
        self._ensure_conversation_rows()
        out: dict[str, dict[str, Any]] = {}
        for r in self.query("SELECT topic, COUNT(*) AS n, MAX(updated_at) AS u FROM conversations GROUP BY topic"):
            out[r["topic"]] = {"conversation_count": r["n"], "updated_at": r["u"], "message_count": 0,
                               "last_message_at": None}
        for r in self.query("SELECT c.topic, COUNT(m.id) AS n, MAX(m.created_at) AS last FROM chat_messages m"
                            " JOIN conversations c ON c.id = m.conversation_id GROUP BY c.topic"):
            if r["topic"] in out:
                out[r["topic"]].update(message_count=r["n"], last_message_at=r["last"])
        return out

    def rename_conversation(self, conversation_id: str, title: str) -> dict[str, Any] | None:
        if self.get_conversation(conversation_id) is None:
            return None
        self.execute("UPDATE conversations SET title=?, titled=1, updated_at=? WHERE id=?",
                     (title, iso(now()), conversation_id))
        return self.get_conversation(conversation_id)

    def auto_title_conversation(self, conversation_id: str, title: str) -> bool:
        """Set the title from the first user message unless it was already titled/renamed."""
        ts = iso(now())
        with self._lock:
            self.execute("INSERT OR IGNORE INTO conversations(id,title,titled,created_at,updated_at) VALUES (?,?,0,?,?)",
                         (conversation_id, NEW_CHAT_TITLE, ts, ts))
            cur = self.execute("UPDATE conversations SET title=?, titled=1 WHERE id=? AND titled=0",
                               (title, conversation_id))
        return cur.rowcount > 0

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            n1 = self.execute("DELETE FROM chat_messages WHERE conversation_id=?", (conversation_id,)).rowcount
            n2 = self.execute("DELETE FROM conversations WHERE id=?", (conversation_id,)).rowcount
            self.execute("DELETE FROM chat_origins WHERE conversation_id=?", (conversation_id,))
        return bool(n1 or n2)

    def set_origin(self, ref_id: str | None, conversation_id: str) -> None:
        if ref_id:
            self.execute("INSERT OR REPLACE INTO chat_origins(ref_id,conversation_id,created_at) VALUES (?,?,?)",
                         (ref_id, conversation_id, iso(now())))

    def origin_conversation(self, *ref_ids: str | None, topic: str | None = None) -> str | None:
        """Conversation that started the given agent/task ids (first match; merged ids resolve to their canonical
        chat); else `topic`'s canonical chat (created on demand), else the most recently updated one."""
        for ref in ref_ids:
            if ref:
                row = self.one("SELECT conversation_id FROM chat_origins WHERE ref_id=?", (ref,))
                if row is not None:
                    return self.alias_target(row["conversation_id"]) or row["conversation_id"]
        if topic:
            return self.ensure_topic_chat(topic)
        row = self.one("SELECT id FROM conversations ORDER BY updated_at DESC, rowid DESC LIMIT 1")
        return row["id"] if row is not None else None

    def chat_history(self, conversation_id: str, limit: int = 100) -> list[ChatMessage]:
        rows = self.query(
            "SELECT data FROM chat_messages WHERE conversation_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (conversation_id, limit),
        )
        return [ChatMessage.model_validate_json(r["data"]) for r in reversed(rows)]

    # ---- events ----
    def save_event(self, e: Event) -> None:
        self.execute(
            "INSERT OR IGNORE INTO events(id,type,ts,project_id,agent_id,task_id,data) VALUES (?,?,?,?,?,?,?)",
            (e.id, e.type, iso(e.ts), e.project_id, e.agent_id, e.task_id, json.dumps(e.data, default=str)),
        )

    def list_events(
        self, limit: int = 50, project_id: str | None = None, include_output: bool = False
    ) -> list[Event]:
        sql, params = "SELECT * FROM events WHERE 1=1", []
        if project_id:
            sql += " AND project_id=?"
            params.append(project_id)
        if not include_output:
            sql += " AND type NOT IN ('agent.output','usage.claude')"
        sql += " ORDER BY ts DESC, rowid DESC LIMIT ?"
        params.append(limit)
        return [
            Event(
                id=r["id"], type=r["type"], ts=r["ts"], project_id=r["project_id"], agent_id=r["agent_id"],
                task_id=r["task_id"], data=json.loads(r["data"] or "{}"),
            )
            for r in self.query(sql, params)
        ]

    # ---- usage ----
    def save_usage(self, u: UsageRecord) -> None:
        self.execute(
            "INSERT OR IGNORE INTO usage_records(id,provider,model,kind,project_id,task_id,input_tokens,"
            "output_tokens,cost_usd,latency_ms,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                u.id, u.provider, u.model, u.kind, u.project_id, u.task_id, u.input_tokens, u.output_tokens,
                u.cost_usd, u.latency_ms, iso(u.created_at),
            ),
        )

    def usage_since(self, since: datetime, limit: int | None = None) -> list[UsageRecord]:
        sql = "SELECT * FROM usage_records WHERE created_at >= ? ORDER BY created_at DESC"
        params: list[Any] = [iso(since)]
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        return [UsageRecord(**dict(r)) for r in self.query(sql, params)]


def start_of_today_utc() -> datetime:
    """Start of the *local* calendar day, expressed in UTC (\"today\" means the user's day)."""
    local_now = datetime.now().astimezone()
    start_local = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_local.astimezone(timezone.utc)


def days_ago(days: float) -> datetime:
    return now() - timedelta(days=days)
