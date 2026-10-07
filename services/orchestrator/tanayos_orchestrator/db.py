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

ACTIVE_AGENT_STATUSES = ("QUEUED", "STARTING", "RUNNING", "WAITING")
OPEN_TASK_STATUSES = ("TODO", "IN_PROGRESS", "BLOCKED", "WAITING")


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

    def close(self) -> None:
        with self._lock:
            self.conn.close()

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
        self.execute(
            "INSERT OR REPLACE INTO chat_messages(id,conversation_id,role,content,created_at,data) VALUES (?,?,?,?,?,?)",
            (m.id, m.conversation_id, m.role, m.content, iso(m.created_at), m.model_dump_json()),
        )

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
