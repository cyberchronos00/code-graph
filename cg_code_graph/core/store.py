"""SQLite graph store. One DB per project. Traversals use recursive CTEs."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable

from .model import EDGE_KINDS, Edge, Node, CONFIDENCE_RANK

# Bump when a restore of an older graph.db would be unsafe (missing tables or columns).
GRAPH_SCHEMA_VERSION = 1

SCHEMA_TABLES = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS nodes(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, fqn TEXT,
  file TEXT, line INTEGER, end_line INTEGER, module TEXT, doc TEXT, lang TEXT,
  entry_kind TEXT, attrs TEXT);
CREATE TABLE IF NOT EXISTS edges(
  id INTEGER PRIMARY KEY, src TEXT NOT NULL, dst TEXT NOT NULL, kind TEXT NOT NULL,
  file TEXT, line INTEGER, confidence TEXT NOT NULL, conf_rank INTEGER NOT NULL, attrs TEXT, gate TEXT);
CREATE TABLE IF NOT EXISTS edge_kinds(kind TEXT PRIMARY KEY, propagates INTEGER, description TEXT);
-- which entry-point kinds reach a node (forward closure from entry points)
CREATE TABLE IF NOT EXISTS node_entry(node_id TEXT, entry_kind TEXT, entry_count INTEGER, sample_entry TEXT,
  PRIMARY KEY(node_id, entry_kind));
-- same closure, but only over edges that are live under a gate scenario (gate column NULL or != scenario)
CREATE TABLE IF NOT EXISTS node_entry_live(scenario TEXT, node_id TEXT, entry_kind TEXT, entry_count INTEGER, sample_entry TEXT,
  PRIMARY KEY(scenario, node_id, entry_kind));
-- guard predicates found by the evaluator: method -> constant value under a scenario
CREATE TABLE IF NOT EXISTS gate_predicates(scenario TEXT, method TEXT, value TEXT, how TEXT, PRIMARY KEY(scenario, method));
-- per-file freshness snapshot recorded at index time (issue #304)
CREATE TABLE IF NOT EXISTS files(
  path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, hash TEXT NOT NULL);
"""

SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS ix_edges_src ON edges(src, kind);
CREATE INDEX IF NOT EXISTS ix_edges_dst ON edges(dst, kind);
CREATE INDEX IF NOT EXISTS ix_nodes_kind ON nodes(kind);
CREATE INDEX IF NOT EXISTS ix_nodes_fqn ON nodes(fqn);
"""

# Full schema including secondary indexes: readers and older callers that expect SCHEMA.
SCHEMA = SCHEMA_TABLES + SCHEMA_INDEXES


def _attrs_json(attrs) -> str | None:
    if not attrs:
        return None
    # Compact + sorted keys: cheaper writes and a stable encoding across runs / worker counts.
    return json.dumps(attrs, default=str, sort_keys=True, separators=(",", ":"))


class GraphStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row

    @classmethod
    def create(cls, path: str | Path, *, indexes: bool = True) -> "GraphStore":
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(p) + suffix)
            if q.exists():
                q.unlink()
        s = cls(p)
        # Fresh bulk index: tables only; secondary indexes after the insert (`indexes=False`).
        s.db.executescript(SCHEMA if indexes else SCHEMA_TABLES)
        s.db.execute("PRAGMA synchronous=NORMAL")
        s.db.execute("PRAGMA temp_store=MEMORY")
        s.db.executemany("INSERT INTO edge_kinds VALUES (?,?,?)",
                         [(k, int(v[0]), v[1]) for k, v in EDGE_KINDS.items()])
        return s

    def write(self, nodes: Iterable[Node], edges: Iterable[Edge]) -> None:
        node_list = sorted(nodes, key=lambda n: n.id)
        edge_list = sorted(edges, key=lambda e: (e.src, e.dst, e.kind, e.file or "", e.line or 0, e.gate or ""))
        node_rows = [(n.id, n.kind, n.name, n.fqn, n.file, n.line, n.end_line, n.module, n.doc, n.lang,
                      n.entry_kind, _attrs_json(n.attrs)) for n in node_list]
        edge_rows = [(e.src, e.dst, e.kind, e.file, e.line, e.confidence, CONFIDENCE_RANK[e.confidence],
                      _attrs_json(e.attrs), e.gate) for e in edge_list]
        with self.db:
            self.db.executemany(
                "INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", node_rows)
            self.db.executemany(
                "INSERT INTO edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate) VALUES (?,?,?,?,?,?,?,?,?)",
                edge_rows)

    def create_indexes(self) -> None:
        """Build secondary indexes after a bulk insert. No-op when they already exist."""
        self.db.executescript(SCHEMA_INDEXES)
        self.db.commit()

    def set_meta(self, **kv) -> None:
        self.db.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)",
                            [(k, json.dumps(v, default=str)) for k, v in kv.items()])
        self.db.commit()

    def meta(self) -> dict:
        return {r["key"]: json.loads(r["value"]) for r in self.db.execute("SELECT * FROM meta")}

    def ensure_files_table(self) -> None:
        """Create the per-file freshness table on graphs built before issue #304."""
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS files("
            "path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, hash TEXT NOT NULL)")
        self.db.commit()

    def node(self, nid: str):
        return self.db.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone()

    def q(self, sql: str, params=()):
        return self.db.execute(sql, params).fetchall()
