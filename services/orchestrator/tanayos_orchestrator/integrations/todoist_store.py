"""Todoist integration state, kept out of the main TanayOS DB:

- data/todoist/links.db (sqlite): one row per Todoist task TanayOS created or tracks —
  todoist_id ↔ (source, source_id) ↔ TanayOS task id. (source, source_id) is unique: that is what makes
  `add_task` idempotent for callers (school deadlines, gmail, briefing, ship reports, TanayOS tasks).
- data/todoist/config.json: user options from the card, TanayOS→Todoist project map, sync token, last sync /
  token-check results. Never the token itself (that lives in the Keychain under "todoist").
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SYNC_MODES = ("all", "remind", "off")

DEFAULT_CONFIG: dict[str, Any] = {
    "sync_mode": "remind",        # all: every new TanayOS task → Todoist; remind: only chat "remind me…"; off
    "complete_two_way": True,      # DONE in TanayOS ⇄ completed in Todoist
    "auto_from_report": False,     # auto-add Claude ship-report blockers (else they're only offered in the card)
    "notify_report_offers": True,  # macOS notification when a report has blockers that could become tasks
    "auto_map_projects": True,     # create "TanayOS / <Project>" in Todoist on first use
    "label": "tanayos",
    "project_map": {},             # TanayOS project id → Todoist project id
    "root_project_id": None,       # the "TanayOS" parent project in Todoist
    "sync_token": "*",
    "last_sync": None,             # {"at", "ok", "detail", "changed"}
    "token_check": None,           # {"at", "ok", "detail"}
    "offers_seen": [],             # ship-report offer keys already notified / auto-added
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TodoistStore:
    def __init__(self, data_dir: Path | str) -> None:
        self.dir = Path(data_dir) / "todoist"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.dir / "config.json"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.dir / "links.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS links (
                    todoist_id TEXT PRIMARY KEY,
                    source TEXT,
                    source_id TEXT,
                    task_id TEXT,              -- TanayOS task id, when linked
                    content TEXT NOT NULL DEFAULT '',
                    project_id TEXT,           -- Todoist project id
                    due TEXT,
                    completed INTEGER NOT NULL DEFAULT 0,
                    deleted INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS links_source ON links(source, source_id)
                    WHERE source IS NOT NULL AND source_id IS NOT NULL;
                CREATE INDEX IF NOT EXISTS links_task ON links(task_id);
                """
            )
            self._db.commit()

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------------ config
    def config(self) -> dict[str, Any]:
        with self._lock:
            data: dict[str, Any] = {}
            if self.config_path.is_file():
                try:
                    data = json.loads(self.config_path.read_text())
                except (OSError, ValueError):
                    data = {}
            out = json.loads(json.dumps(DEFAULT_CONFIG))
            out.update(data)
            if out.get("sync_mode") not in SYNC_MODES:
                out["sync_mode"] = DEFAULT_CONFIG["sync_mode"]
            return out

    def update_config(self, **changes: Any) -> dict[str, Any]:
        with self._lock:
            cfg = self.config()
            cfg.update(changes)
            tmp = self.config_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(cfg, indent=1, default=str))
            os.replace(tmp, self.config_path)
            return cfg

    # ------------------------------------------------------------------ links
    @staticmethod
    def _row(r: sqlite3.Row | None) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        d["completed"] = bool(d["completed"])
        d["deleted"] = bool(d["deleted"])
        return d

    def by_source(self, source: str, source_id: str) -> dict | None:
        with self._lock:
            return self._row(self._db.execute(
                "SELECT * FROM links WHERE source=? AND source_id=?", (source, source_id)).fetchone())

    def by_todoist(self, todoist_id: str) -> dict | None:
        with self._lock:
            return self._row(self._db.execute("SELECT * FROM links WHERE todoist_id=?", (str(todoist_id),)).fetchone())

    def by_task(self, task_id: str) -> dict | None:
        with self._lock:
            return self._row(self._db.execute(
                "SELECT * FROM links WHERE task_id=? AND deleted=0 ORDER BY created_at DESC", (task_id,)).fetchone())

    def add_link(self, *, todoist_id: str, source: str | None, source_id: str | None, task_id: str | None,
                 content: str, project_id: str | None, due: str | None, completed: bool = False) -> dict:
        ts = utcnow()
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO links(todoist_id,source,source_id,task_id,content,project_id,due,completed,"
                "deleted,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,0,?,?)",
                (str(todoist_id), source, source_id, task_id, content, project_id, due, int(completed), ts, ts),
            )
            self._db.commit()
        return self.by_todoist(todoist_id) or {}

    def set_link(self, todoist_id: str, **changes: Any) -> None:
        if not changes:
            return
        cols = ", ".join(f"{k}=?" for k in changes)
        vals = [int(v) if isinstance(v, bool) else v for v in changes.values()]
        with self._lock:
            self._db.execute(f"UPDATE links SET {cols}, updated_at=? WHERE todoist_id=?",
                             (*vals, utcnow(), str(todoist_id)))
            self._db.commit()

    def links(self, *, source: str | None = None, open_only: bool = False, limit: int = 500) -> list[dict]:
        sql, params = "SELECT * FROM links WHERE deleted=0", []
        if source:
            sql += " AND source=?"
            params.append(source)
        if open_only:
            sql += " AND completed=0"
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            return [self._row(r) for r in self._db.execute(sql, params).fetchall()]  # type: ignore[misc]

    def counts(self) -> dict[str, int]:
        with self._lock:
            r = self._db.execute(
                "SELECT COUNT(*) n, SUM(CASE WHEN completed=0 THEN 1 ELSE 0 END) open, "
                "SUM(CASE WHEN task_id IS NOT NULL THEN 1 ELSE 0 END) linked FROM links WHERE deleted=0").fetchone()
        return {"total": r["n"] or 0, "open": r["open"] or 0, "linked": r["linked"] or 0}
