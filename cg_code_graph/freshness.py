"""Native graph freshness: git HEAD, branch, and per-file mtime / size / content hash (issue #304).

A full or incremental index writes `git_head`, `git_ref`, `indexed_at` and a `files` table into the
graph DB. Status, incremental re-index, auto-refresh and watch read that snapshot. Directories that
are not a git checkout fall back to the file table alone. External `.cg-head` stamps stay written
for older readers; they are not required to decide freshness.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from .core.store import GraphStore

# Skip the same directories watch / refresh already ignore, plus a few cache trees.
_SKIP_DIRS = frozenset({
    ".git", "node_modules", "vendor", "build", "dist", "target", "out",
    ".next", ".nuxt", ".dart_tool", "__pycache__", ".venv", "venv",
    ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".hg", ".svn",
})

# Extra files that change how a project is indexed even when they are not source.
_MARKERS = frozenset({
    ".cg.yaml", "pyproject.toml", "setup.py", "setup.cfg", "package.json", "tsconfig.json",
    "composer.json", "go.mod", "Cargo.toml", "Package.swift", "pom.xml", "build.gradle",
    "build.gradle.kts",
})


def _git(root, args, timeout=12) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", *args],
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def is_git(root) -> bool:
    out = _git(root, ["rev-parse", "--is-inside-work-tree"])
    return (out or "").strip() == "true"


def git_head(root) -> str | None:
    out = _git(root, ["rev-parse", "HEAD"])
    sha = (out or "").strip()
    return sha or None


def git_ref(root) -> str | None:
    """Current branch name, or the short SHA when HEAD is detached."""
    if not is_git(root):
        return None
    branch = (_git(root, ["rev-parse", "--abbrev-ref", "HEAD"]) or "").strip()
    if branch and branch != "HEAD":
        return branch
    sha = git_head(root)
    return sha[:12] if sha else "HEAD"


def working_tree_dirty(root) -> bool:
    if not is_git(root):
        return False
    out = _git(root, ["status", "--porcelain", "-uno"])
    if out is None:
        return False
    if out.strip():
        return True
    untracked = _git(root, ["ls-files", "-o", "--exclude-standard"])
    return bool((untracked or "").strip())


def _supported_exts() -> frozenset[str]:
    from .coverage import SUPPORTED
    return frozenset(ext for group in SUPPORTED.values() for ext in group)


def _skip_rel(rel: str) -> bool:
    return any(part in _SKIP_DIRS or part.startswith("._") for part in Path(rel).parts)


def _db_sidecar(root: Path, rel: str, db: str | None) -> bool:
    if not db:
        return False
    try:
        abs_p = str((root / rel).resolve())
        skip = str(Path(db).resolve())
    except OSError:
        return False
    return abs_p == skip or abs_p.startswith(skip + ".") or abs_p.startswith(skip + "-")


def list_relevant_files(root, db: str | None = None) -> list[str]:
    """Root-relative source and marker files that affect the graph."""
    rootp = Path(root).resolve()
    if not rootp.is_dir():
        return []
    exts = _supported_exts()
    found: list[str] = []
    git_list = None
    if is_git(rootp):
        raw = _git(rootp, ["ls-files", "-z", "-c", "-o", "--exclude-standard"])
        if raw is not None:
            git_list = [p for p in raw.split("\0") if p]
    if git_list is not None:
        candidates = git_list
    else:
        candidates = []
        for dp, dns, fns in os.walk(rootp):
            dns[:] = [d for d in dns if d not in _SKIP_DIRS and not d.startswith("._")]
            rel_dir = os.path.relpath(dp, rootp)
            rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            for fn in fns:
                if fn.startswith("._"):
                    continue
                candidates.append(f"{rel_dir}/{fn}" if rel_dir else fn)
    for rel in candidates:
        rel = rel.replace("\\", "/")
        if _skip_rel(rel) or _db_sidecar(rootp, rel, db):
            continue
        name = Path(rel).name
        ext = Path(rel).suffix.lower()
        if ext in exts or name in _MARKERS or rel in _MARKERS:
            found.append(rel)
    return sorted(dict.fromkeys(found))


def file_hash(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return hashlib.sha256(data).hexdigest()


def snapshot_file(root: Path, rel: str) -> dict | None:
    path = root / rel
    try:
        st = path.lstat()
    except OSError:
        return None
    if not path.is_file():
        return None
    digest = file_hash(path)
    if digest is None:
        return None
    return {"path": rel, "mtime_ns": int(st.st_mtime_ns), "size": int(st.st_size), "hash": digest}


def snapshot_tree(root, db: str | None = None) -> dict[str, dict]:
    rootp = Path(root).resolve()
    out = {}
    for rel in list_relevant_files(rootp, db):
        snap = snapshot_file(rootp, rel)
        if snap:
            out[rel] = snap
    return out


def ensure_schema(store: GraphStore) -> None:
    store.ensure_files_table()


def load_files(store: GraphStore) -> dict[str, dict]:
    ensure_schema(store)
    try:
        rows = store.db.execute("SELECT path, mtime_ns, size, hash FROM files").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    return {r["path"]: {"path": r["path"], "mtime_ns": r["mtime_ns"], "size": r["size"], "hash": r["hash"]}
            for r in rows}


def record(store: GraphStore, root, db: str | None = None) -> dict:
    """Write git HEAD / ref and the per-file snapshot into an open graph."""
    ensure_schema(store)
    rootp = Path(root).resolve()
    snaps = snapshot_tree(rootp, db or store.path)
    store.db.execute("DELETE FROM files")
    store.db.executemany(
        "INSERT INTO files(path, mtime_ns, size, hash) VALUES (?,?,?,?)",
        [(s["path"], s["mtime_ns"], s["size"], s["hash"]) for s in snaps.values()])
    head = git_head(rootp)
    ref = git_ref(rootp)
    indexed_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    meta = {"indexed_at": indexed_at, "git_head": head, "git_ref": ref,
            "freshness_files": len(snaps)}
    if head:
        meta["commit"] = head
    store.set_meta(**meta)
    return {"git_head": head, "git_ref": ref, "indexed_at": indexed_at, "files": len(snaps)}


def record_db(db: str, root) -> dict:
    store = GraphStore(db)
    try:
        return record(store, root, db)
    finally:
        store.db.close()


def _git_delta(root: Path, indexed_head: str | None) -> dict[str, list[str]]:
    changed, added, deleted, untracked, renamed = [], [], [], [], []
    extra = _git(root, ["ls-files", "-z", "-o", "--exclude-standard"]) or ""
    untracked = [p for p in extra.split("\0") if p and not _skip_rel(p)]
    if indexed_head:
        raw = _git(root, ["diff", "--relative", "--name-status", "-z", "-M", indexed_head, "--"])
        if raw is not None:
            parts = raw.split("\0")
            i = 0
            while i < len(parts):
                st = parts[i]
                i += 1
                if not st:
                    continue
                code = st[0]
                if code in "RC" and i + 1 < len(parts):
                    old, new = parts[i], parts[i + 1]
                    i += 2
                    renamed.extend([old, new])
                    deleted.append(old)
                    added.append(new)
                elif i < len(parts):
                    path = parts[i]
                    i += 1
                    if code == "A":
                        added.append(path)
                    elif code == "D":
                        deleted.append(path)
                    else:
                        changed.append(path)
    dirty = _git(root, ["diff", "--relative", "--name-only", "-z"]) or ""
    staged = _git(root, ["diff", "--relative", "--name-only", "--cached", "-z"]) or ""
    for p in (dirty + staged).split("\0"):
        if p and p not in changed:
            changed.append(p)
    return {"changed": changed, "added": added, "deleted": deleted,
            "untracked": untracked, "renamed": renamed}


def delta(root, store: GraphStore, db: str | None = None) -> dict:
    """Changed / added / deleted / untracked-relevant files versus the recorded snapshot."""
    rootp = Path(root).resolve()
    indexed = load_files(store)
    current = snapshot_tree(rootp, db or store.path)
    changed, added, deleted = [], [], []
    for rel, snap in current.items():
        prev = indexed.get(rel)
        if prev is None:
            added.append(rel)
            continue
        if prev["mtime_ns"] == snap["mtime_ns"] and prev["size"] == snap["size"]:
            continue
        if prev["hash"] == snap["hash"]:
            continue
        changed.append(rel)
    for rel in indexed:
        if rel not in current:
            deleted.append(rel)
    untracked: list[str] = []
    renamed: list[str] = []
    meta = store.meta() or {}
    indexed_head = meta.get("git_head") or (meta.get("commit") if isinstance(meta.get("commit"), str) else None)
    if is_git(rootp):
        g = _git_delta(rootp, indexed_head if isinstance(indexed_head, str) else None)
        relevant = set(current) | set(indexed)
        # The files table is the working-tree snapshot. Git paths only fill gaps when that
        # snapshot is missing, or when a git path is still absent from the recorded table.
        if not indexed:
            for key, bucket in (("changed", changed), ("added", added), ("deleted", deleted)):
                for p in g[key]:
                    if p in relevant or Path(p).suffix.lower() in _supported_exts() or Path(p).name in _MARKERS:
                        if p not in bucket:
                            bucket.append(p)
        untracked = [p for p in g["untracked"]
                     if (Path(p).suffix.lower() in _supported_exts() or Path(p).name in _MARKERS)
                     and p not in indexed]
        for p in untracked:
            if p not in added and p not in changed:
                added.append(p)
        if not indexed:
            renamed = g["renamed"]
            for p in renamed:
                if p not in changed and p not in added and p not in deleted:
                    if p not in current and p not in deleted:
                        deleted.append(p)
                    elif p in current and p not in indexed and p not in added:
                        added.append(p)
    files = list(dict.fromkeys([*changed, *added, *deleted, *untracked, *renamed]))
    return {"changed": sorted(changed), "added": sorted(added), "deleted": sorted(deleted),
            "untracked": sorted(untracked), "renamed": sorted(dict.fromkeys(renamed)),
            "files": files}


def inspect(db: str, root: str | None = None) -> dict:
    """Freshness report for one graph. Never raises: a missing DB is `missing`."""
    path = Path(db)
    if not path.is_file() or path.stat().st_size == 0:
        return {"status": "missing", "fresh": False, "stale": True, "db": str(path)}
    store = GraphStore(str(path))
    try:
        meta = store.meta() or {}
        root = root or meta.get("root")
        rootp = Path(root).resolve() if root else None
        indexed_head = meta.get("git_head") or (meta.get("commit") if isinstance(meta.get("commit"), str) else None)
        indexed_ref = meta.get("git_ref")
        indexed_at = meta.get("indexed_at")
        files_recorded = bool(load_files(store))
        head = git_head(rootp) if rootp and rootp.is_dir() else None
        ref = git_ref(rootp) if rootp and rootp.is_dir() else None
        dirty = working_tree_dirty(rootp) if rootp and rootp.is_dir() else False
        d = {"changed": [], "added": [], "deleted": [], "untracked": [], "renamed": [], "files": []}
        if rootp and rootp.is_dir() and (files_recorded or indexed_head):
            d = delta(rootp, store, str(path))
        elif rootp and rootp.is_dir() and not files_recorded:
            # Older graph: any relevant file newer than the DB counts as changed.
            try:
                db_mtime = path.stat().st_mtime_ns
            except OSError:
                db_mtime = 0
            for rel in list_relevant_files(rootp, str(path)):
                try:
                    if (rootp / rel).lstat().st_mtime_ns > db_mtime:
                        d["changed"].append(rel)
                except OSError:
                    d["deleted"].append(rel)
            d["files"] = list(d["changed"])
        head_moved = bool(indexed_head and head and indexed_head != head)
        stale = bool(d["files"] or head_moved)
        status = "fresh" if not stale else "stale"
        if not indexed_head and not files_recorded:
            status = "unknown"
        return {
            "status": status,
            "fresh": status == "fresh",
            "stale": status == "stale",
            "git_head": indexed_head,
            "head": head,
            "git_ref": indexed_ref,
            "ref": ref,
            "indexed_at": indexed_at,
            "dirty": dirty,
            "changed": len(d["changed"]),
            "added": len(d["added"]),
            "deleted": len(d["deleted"]),
            "untracked": len(d["untracked"]),
            "changed_files": len(d["files"]),
            "files": d["files"][:50],
            "root": str(rootp) if rootp else None,
            "git": bool(rootp and is_git(rootp)),
        }
    finally:
        store.db.close()


def concise(report: dict) -> dict:
    """Small object for CLI JSON and MCP structured replies."""
    keys = ("status", "git_head", "head", "git_ref", "indexed_at", "dirty",
            "changed", "added", "deleted", "untracked", "changed_files")
    return {k: report.get(k) for k in keys if k in report}


def render(report: dict) -> str:
    if report.get("status") == "missing":
        return f"status: missing\ndb: {report.get('db')}"
    lines = [
        f"status: {report.get('status')}",
        f"git_head: {report.get('git_head') or '-'}",
        f"head: {report.get('head') or '-'}",
        f"ref: {report.get('ref') or report.get('git_ref') or '-'}",
        f"indexed_at: {report.get('indexed_at') or '-'}",
        f"dirty: {'yes' if report.get('dirty') else 'no'}",
        (f"files: changed {report.get('changed', 0)}  added {report.get('added', 0)}  "
         f"deleted {report.get('deleted', 0)}  untracked {report.get('untracked', 0)}"),
    ]
    return "\n".join(lines)


def auto_refresh_enabled(flag: bool = False, root: str | None = None) -> bool:
    if flag:
        return True
    if os.environ.get("CG_AUTO_REFRESH") == "1":
        return True
    if os.environ.get("CG_NO_AUTO_REFRESH") == "1":
        return False
    if root:
        try:
            from .config import load as load_config
            cfg = load_config(root) or {}
            if cfg.get("auto_refresh") is True:
                return True
        except Exception:  # noqa: BLE001
            return False
    return False
