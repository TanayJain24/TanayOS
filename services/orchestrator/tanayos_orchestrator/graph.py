"""Minimal graph layer over the SQLite `relations` table.

Kept deliberately small so it can be swapped for Neo4j later: nodes are (type, id) pairs,
edges are (src) -[rel]-> (dst). Relations used today:
  Project -HAS_TASK-> Task, Task -ASSIGNED_TO-> Agent, Agent -WORKS_IN-> Project
"""
from __future__ import annotations

from dataclasses import dataclass

from tanayos_core.models import now

from .db import Database, iso


@dataclass(frozen=True)
class Relation:
    src_type: str
    src_id: str
    rel: str
    dst_type: str
    dst_id: str
    ts: str


class GraphStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add_relation(self, src_type: str, src_id: str, rel: str, dst_type: str, dst_id: str) -> None:
        if not (src_id and dst_id):
            return
        self.db.execute(
            "INSERT OR IGNORE INTO relations(src_type,src_id,rel,dst_type,dst_id,ts) VALUES (?,?,?,?,?,?)",
            (src_type, src_id, rel, dst_type, dst_id, iso(now())),
        )

    def remove_relation(self, src_type: str, src_id: str, rel: str, dst_type: str, dst_id: str) -> None:
        self.db.execute(
            "DELETE FROM relations WHERE src_type=? AND src_id=? AND rel=? AND dst_type=? AND dst_id=?",
            (src_type, src_id, rel, dst_type, dst_id),
        )

    def query(
        self,
        *,
        src_type: str | None = None,
        src_id: str | None = None,
        rel: str | None = None,
        dst_type: str | None = None,
        dst_id: str | None = None,
        limit: int = 1000,
    ) -> list[Relation]:
        sql, params = "SELECT * FROM relations WHERE 1=1", []
        for col, val in (("src_type", src_type), ("src_id", src_id), ("rel", rel), ("dst_type", dst_type), ("dst_id", dst_id)):
            if val is not None:
                sql += f" AND {col}=?"
                params.append(val)
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        return [Relation(**dict(r)) for r in self.db.query(sql, params)]

    def neighbors(self, node_type: str, node_id: str) -> list[Relation]:
        """All edges touching a node, in either direction."""
        return self.query(src_type=node_type, src_id=node_id) + self.query(dst_type=node_type, dst_id=node_id)
