"""Incremental reindex of changed files (issues #145 and #304).

`cg index --incremental`, `cg refresh`, `cg watch` and the MCP / CLI auto-refresh path reuse the
PR overlay merge: copy the current graph, re-index only the changed files plus a one-hop context,
then replace those files' nodes and edges. The live database is never written in place; the caller
publishes the destination with an atomic rename.

Change detection uses the per-file snapshot in the graph DB (mtime, size, content hash), plus git
diff / untracked files when the root is a checkout. A missing snapshot falls back to git commit
metadata. A full rebuild is used when the change set is large, the database is a workspace
`apps:` graph, or the incremental pass fails.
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
    """Root-relative files that differ from the graph. None when the set cannot be computed
    (combined graph, missing DB). Works in git and non-git directories."""
    from .core.store import GraphStore
    from .freshness import delta, load_files

    rootp = _root_path(root)
    if not os.path.isfile(db) or os.path.getsize(db) == 0:
        return None
    store = GraphStore(db)
    try:
        meta = store.meta() or {}
        if meta.get("repos"):
            return None
        recorded = load_files(store)
        if recorded:
            return list(delta(rootp, store, db)["files"])
        from .fresh import graph_commit
        sha = graph_commit(store, db, str(rootp))
    finally:
        store.db.close()
    if not sha:
        # No snapshot and no commit: treat every relevant file newer than the DB as changed.
        from .freshness import list_relevant_files
        try:
            db_mtime = os.stat(db).st_mtime_ns
        except OSError:
            db_mtime = 0
        extra = []
        for rel in list_relevant_files(rootp, db):
            try:
                if (rootp / rel).lstat().st_mtime_ns > db_mtime:
                    extra.append(rel)
            except OSError:
                extra.append(rel)
        return extra
    from .overlay import OverlayError, changed_files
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
    return list(dict.fromkeys([*files, *extra]))


def _decl_names(root: Path, files: list[str]) -> list[str]:
    from .diff_impact import _DECL
    names = []
    for rel in files:
        path = root / rel
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            m = _DECL.match(line)
            if m and len(m.group(1)) > 2:
                names.append(m.group(1))
    return list(dict.fromkeys(names))[:40]


def _grep_local(root: Path, names: list[str]) -> list[str]:
    if not names:
        return []
    from .freshness import list_relevant_files
    hits = []
    needles = [n.encode() for n in names]
    for rel in list_relevant_files(root):
        try:
            data = (root / rel).read_bytes()
        except OSError:
            continue
        if any(n in data for n in needles):
            hits.append(rel)
    return hits


def _dependent_files(st, files: list[str]) -> list[str]:
    """Unchanged files whose edges touch a symbol defined in a changed file."""
    if not files:
        return []
    q = ",".join("?" * len(files))
    ids = [r[0] for r in st.db.execute(f"SELECT id FROM nodes WHERE file IN ({q})", files)]
    if not ids:
        return []
    out = []
    for i in range(0, len(ids), 200):
        chunk = ids[i:i + 200]
        marks = ",".join("?" * len(chunk))
        rows = st.db.execute(
            f"SELECT DISTINCT file FROM edges WHERE file IS NOT NULL AND file NOT IN ({q}) "
            f"AND (src IN ({marks}) OR dst IN ({marks}))",
            [*files, *chunk, *chunk]).fetchall()
        for r in rows:
            f = r[0] if not hasattr(r, "keys") else r["file"]
            if f and f not in files and f not in out:
                out.append(f)
    return out


def _rebuild_node_entry(dest_db: str) -> None:
    """Recompute node_entry from the merged graph so reachability matches a full index."""
    from .core.model import Edge, Node
    from .core.plugin import GraphBuilder
    from .indexer import tag_entries

    db = sqlite3.connect(dest_db)
    db.row_factory = sqlite3.Row
    try:
        builder = GraphBuilder()
        for r in db.execute("SELECT * FROM nodes"):
            attrs = json.loads(r["attrs"]) if r["attrs"] else {}
            builder.nodes[r["id"]] = Node(
                id=r["id"], kind=r["kind"], name=r["name"], fqn=r["fqn"], file=r["file"],
                line=r["line"], end_line=r["end_line"], module=r["module"], doc=r["doc"],
                lang=r["lang"], attrs=attrs, entry_kind=r["entry_kind"])
        for r in db.execute("SELECT src, dst, kind, file, line, confidence, attrs, gate FROM edges"):
            attrs = json.loads(r["attrs"]) if r["attrs"] else {}
            e = Edge(src=r["src"], dst=r["dst"], kind=r["kind"], file=r["file"], line=r["line"],
                     confidence=r["confidence"], attrs=attrs, gate=r["gate"])
            builder.edges[(e.src, e.dst, e.kind, e.file, e.line, e.gate)] = e
        rows = tag_entries(builder)
        db.execute("DELETE FROM node_entry")
        db.executemany("INSERT INTO node_entry VALUES (?,?,?,?)", rows)
        db.commit()
    finally:
        db.close()


def apply(src_db: str, dest_db: str, root, files: list[str], meta: dict | None = None) -> dict:
    """Write an incrementally updated graph at `dest_db`. Returns {nodes, files, seconds}."""
    from .fresh import graph_commit
    from .freshness import is_git, record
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
        files = list(dict.fromkeys([*files, *_dependent_files(st, files)]))[:MAX_FILES]
        present = [f for f in files if _content(rootp, None, f) is not None]
        if graph_sha and is_git(rootp):
            names = _added_names(rootp, graph_sha, None)
            grep = _grep_files(rootp, names, None)
        else:
            names = _decl_names(rootp, present)
            grep = _grep_local(rootp, names)
        context: list[str] = []
        for f in (_neighbor_files(st, files) + grep + _declaring_files(st, rootp, None, present)):
            if f not in files and f not in context:
                context.append(f)
        context = context[:MAX_CONTEXT]
        work = Path(str(dest_db) + ".incr")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        src = work / "src"
        wanted = list(dict.fromkeys(present + context + [m for m in MANIFESTS]))
        from .l10n import catalog_rels, looks_like_i18n_source
        if any(looks_like_i18n_source(f) for f in files):
            for rel in catalog_rels(rootp):
                if rel not in wanted:
                    wanted.append(rel)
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
        if present or context:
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
            dst.commit()
            nodes = dst.execute("SELECT count(*) FROM nodes").fetchone()[0]
        finally:
            try:
                srcdb.close()
            except Exception:  # noqa: BLE001
                pass
            dst.close()
        try:
            _rebuild_node_entry(dest_db)
        except Exception:  # noqa: BLE001
            pass
        rec = GraphStore(dest_db)
        try:
            record(rec, rootp, dest_db)
        finally:
            rec.db.close()
        head = _git_head(rootp) or graph_sha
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


def _publish(tmp: str, db: str) -> None:
    dest = Path(db)
    dest.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(dest) + suffix)
        if side.exists():
            try:
                side.unlink()
            except OSError:
                pass
    os.replace(tmp, db)


def update(root, db: str, name: str | None = None, *, incremental_only: bool = False,
           max_files: int | None = None) -> dict:
    """Bring `db` up to date with `root`. Incremental when the change set is small.

    Writes a sibling temp file and replaces `db` with `os.replace`. Returns a small stats dict.
    """
    from .freshness import inspect
    from .indexer import index_project

    rootp = _root_path(root)
    db_exists = os.path.isfile(db) and os.path.getsize(db) > 0
    if not db_exists:
        if incremental_only:
            raise IncrementalError(f"no graph at {db}")
        stats = index_project(rootp, db, name)
        return {"mode": "full", "nodes": stats.get("nodes"), "files": [], "seconds": stats.get("index_seconds")}
    report = inspect(db, str(rootp))
    files = changed_paths(str(rootp), db) or []
    if report.get("status") == "fresh" and not files:
        return {"mode": "unchanged", "nodes": None, "files": [], "seconds": 0}
    if not files:
        from .freshness import record_db
        record_db(db, rootp)
        return {"mode": "metadata", "nodes": None, "files": [], "seconds": 0}
    cap = max_files if max_files is not None else MAX_FILES
    tmp = db + ".incr.tmp"
    if os.path.exists(tmp):
        os.unlink(tmp)
    t0 = time.time()
    used_incremental = False
    info: dict = {}
    try:
        if files and len(files) <= cap:
            try:
                info = apply(db, tmp, rootp, files)
                used_incremental = True
            except IncrementalError:
                if incremental_only:
                    raise
                used_incremental = False
        elif incremental_only:
            raise IncrementalError("incremental update is not safe")
        if not used_incremental:
            from .core.store import GraphStore
            meta = {}
            st = GraphStore(db)
            try:
                meta = st.meta() or {}
            finally:
                st.db.close()
            stats = index_project(rootp, tmp, name or meta.get("project"),
                                  redact_salt=meta.get("redact_salt"))
            info = {"nodes": stats.get("nodes"), "files": files, "seconds": stats.get("index_seconds")}
        if not info.get("nodes"):
            raise IncrementalError("refresh produced 0 nodes")
        _publish(tmp, db)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        shutil.rmtree(Path(tmp + ".incr"), ignore_errors=True)
    return {"mode": "incremental" if used_incremental else "full",
            "nodes": info.get("nodes"), "files": info.get("files") or files,
            "seconds": round(time.time() - t0, 2)}
