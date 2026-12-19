"""Incremental reindex of changed files (issue #145).

`cg refresh`, `cg watch` and the MCP staleness path reuse the PR overlay merge: copy the
current graph, re-index only the changed files plus a one-hop context, then replace those
files' nodes and edges. The live database is never written in place; the caller publishes
the destination with the same atomic rename as a full refresh.

A full rebuild is used when the graph has no recorded commit, the change set is large, the
database is a workspace `apps:` graph, or the incremental pass fails.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

MAX_FILES = 80
MCP_MAX_FILES = 24


class IncrementalError(RuntimeError):
    """The incremental pass could not produce a usable graph."""


def _root_path(root) -> Path:
    return Path(root).resolve()


def changed_paths(root, db: str) -> list[str] | None:
    """Root-relative files that differ from the graph: git diff vs the recorded commit, untracked
    files, and listed files whose mtime is newer than the database. None when the set cannot be
    computed (no commit, not a checkout, git failed)."""
    from .fresh import graph_commit
    from .overlay import OverlayError, changed_files
    from .core.store import GraphStore

    rootp = _root_path(root)
    if not os.path.isfile(db) or os.path.getsize(db) == 0:
        return None
    store = GraphStore(db)
    try:
        meta = store.meta() or {}
        if meta.get("repos"):
            return None
        sha = graph_commit(store, db, str(rootp))
    finally:
        store.db.close()
    if not sha:
        return None
    try:
        files = list(changed_files(rootp, sha, None))
    except OverlayError:
        return None
    except Exception:  # noqa: BLE001
        return None
    try:
        db_mtime = os.stat(db).st_mtime_ns
    except OSError:
        db_mtime = 0
    extra = []
    from .hooks import _listed_files
    listed = _listed_files(rootp) or []
    known = set(files)
    for rel in listed:
        if rel in known:
            continue
        try:
            if (rootp / rel).lstat().st_mtime_ns > db_mtime:
                extra.append(rel)
        except OSError:
            extra.append(rel)
    out = list(dict.fromkeys([*files, *extra]))
    return out


def apply(src_db: str, dest_db: str, root, files: list[str], meta: dict | None = None) -> dict:
    """Write an incrementally updated graph at `dest_db`. Returns {nodes, files, seconds}."""
    from .fresh import graph_commit
    from .indexer import _git_head, index_project
    from .overlay import (MANIFESTS, MAX_CONTEXT, OverlayError, _added_names, _content,
                          _declaring_files, _grep_files, _merge, _neighbor_files)
    from .core.store import GraphStore
    from .mcp_graphs import write_cg_head

    t0 = time.time()
    rootp = _root_path(root)
    if not files:
        raise IncrementalError("no changed files")
    if not os.path.isfile(src_db) or os.path.getsize(src_db) == 0:
        raise IncrementalError(f"no graph at {src_db}")
    st = GraphStore(src_db)
    try:
        meta = meta or (st.meta() or {})
        graph_sha = graph_commit(st, src_db, str(rootp))
        if not graph_sha:
            raise IncrementalError("the graph has no recorded commit")
        present = [f for f in files if _content(rootp, None, f) is not None]
        names = _added_names(rootp, graph_sha, None)
        context: list[str] = []
        for f in (_neighbor_files(st, files) + _grep_files(rootp, names, None)
                  + _declaring_files(st, rootp, None, present)):
            if f not in files and f not in context:
                context.append(f)
        context = context[:MAX_CONTEXT]
        work = Path(str(dest_db) + ".incr")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        src = work / "src"
        wanted = list(dict.fromkeys(present + context + [m for m in MANIFESTS]))
        for rel in list(wanted):
            if rel.endswith(".py"):
                parent = Path(rel).parent
                while str(parent) not in ("", "."):
                    wanted.append(str(parent / "__init__.py"))
                    parent = parent.parent
        for rel in dict.fromkeys(wanted):
            content = _content(rootp, None, rel)
            if content is None:
                continue
            dest = src / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        odb = work / "overlay.db"
        if present:
            index_project(src, odb, meta.get("project") or rootp.name, redact_salt=meta.get("redact_salt"))
        else:
            GraphStore.create(odb).db.close()
        dest_path = Path(dest_db)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if dest_path.exists():
            dest_path.unlink()
        srcdb = sqlite3.connect(src_db)
        dst = sqlite3.connect(dest_db)
        try:
            with dst:
                srcdb.backup(dst)
            srcdb.close()
            _merge(dst, odb, files, context)
            head = _git_head(rootp) or graph_sha
            dst.execute("INSERT OR REPLACE INTO meta VALUES ('commit', ?)", (json.dumps(head),))
            dst.execute("INSERT OR REPLACE INTO meta VALUES ('indexed_at', ?)",
                        (json.dumps(time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())),))
            dst.execute("DELETE FROM meta WHERE key = 'overlay'")
            dst.commit()
            nodes = dst.execute("SELECT count(*) FROM nodes").fetchone()[0]
        finally:
            try:
                srcdb.close()
            except Exception:  # noqa: BLE001
                pass
            dst.close()
        if head:
            try:
                write_cg_head(dest_db, head)
            except OSError:
                pass
        if not nodes:
            raise IncrementalError("incremental refresh produced 0 nodes")
        return {"nodes": int(nodes), "files": list(files), "context": len(context),
                "seconds": round(time.time() - t0, 2)}
    except IncrementalError:
        raise
    except OverlayError as ex:
        raise IncrementalError(str(ex)) from ex
    except Exception as ex:  # noqa: BLE001
        raise IncrementalError(f"{type(ex).__name__}: {ex}") from ex
    finally:
        st.db.close()
        shutil.rmtree(Path(str(dest_db) + ".incr"), ignore_errors=True)
