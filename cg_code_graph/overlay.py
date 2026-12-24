"""PR overlay: re-index only the files changed since the graph's commit and merge them over a copy of the graph.

The main graph DB is never modified. The overlay copies it (SQLite backup) into the cache
(`<cache>/overlay/<graph sha8>-<head sha8>-<content key>/graph.db`, reused while the changed files stay the same),
removes the nodes and edges of the changed files (deleted files included), and inserts what an index of those files
at the head produced. That index runs on a sparse copy of the checkout: the changed files, the files the graph links
to or from them (one hop), the files that name a declaration the change adds (`git grep -w`), the project manifests,
and Python package `__init__.py` files, so calls between changed and unchanged code still resolve. From the unchanged
context files only the edges that reach a changed file's symbols are taken. Ids are FQN-based, so an unchanged file's
edge into a re-indexed symbol keeps resolving; an edge into a symbol that moved is re-pointed by FQN, and one into a
symbol that no longer exists is dropped.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from .core.store import GraphStore

MANIFESTS = ("composer.json", "package.json", "tsconfig.json", "jsconfig.json", "pyproject.toml", "setup.py", "setup.cfg",
             "requirements.txt", ".cg.yaml", ".cg.yml", "artisan", "nuxt.config.ts", "nuxt.config.js", "go.mod",
             "Cargo.toml", "pubspec.yaml", "settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts",
             "Package.swift", "next.config.js", "next.config.ts", "nest-cli.json", "manage.py")
MAX_CONTEXT = 300
MAX_NAMES = 60


class OverlayError(RuntimeError):
    """The overlay could not be built; callers fall back to the plain graph."""


def _git(root, args, check=True) -> str:
    proc = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise OverlayError((proc.stderr or "git failed").strip().splitlines()[0] if proc.stderr else "git failed")
    return proc.stdout if proc.returncode == 0 else ""


def _content(root: Path, rev: str | None, path: str) -> bytes | None:
    if rev is None:
        p = root / path
        try:
            return p.read_bytes() if p.is_file() else None
        except OSError:
            return None
    proc = subprocess.run(["git", "-C", str(root), "show", f"{rev}:./{path}"], capture_output=True)
    return proc.stdout if proc.returncode == 0 else None


def changed_files(root, graph_sha: str, head: str | None) -> list[str]:
    """Root-relative paths changed between the graph's commit and `head` (None: the working tree, untracked included);
    a rename lists both paths."""
    revs = [graph_sha, head] if head else [graph_sha]
    raw = _git(root, ["diff", "--relative", "--name-status", "-z", "-M", *revs, "--"])
    parts = [p for p in raw.split("\0")]
    out, i = [], 0
    while i < len(parts):
        st = parts[i]
        i += 1
        if not st:
            continue
        if st[0] in "RC":
            out += [parts[i], parts[i + 1]]
            i += 2
        else:
            out.append(parts[i])
            i += 1
    if head is None:
        out += [p for p in _git(root, ["ls-files", "-o", "--exclude-standard", "-z"]).split("\0") if p]
    return sorted(dict.fromkeys(out))


def _added_names(root, graph_sha: str, head: str | None) -> list[str]:
    from .diff_impact import _DECL
    revs = [graph_sha, head] if head else [graph_sha]
    names = []
    for line in _git(root, ["diff", "--relative", "--no-color", "--no-ext-diff", "-U0", *revs, "--"], check=False).splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            m = _DECL.match(line[1:])
            if m and len(m.group(1)) > 2:
                names.append(m.group(1))
    return list(dict.fromkeys(names))[:MAX_NAMES]


def _grep_files(root, names: list[str], head: str | None) -> list[str]:
    if not names:
        return []
    args = ["grep", "-l", "-w", "-F", "-I"]
    for n in names:
        args += ["-e", n]
    if head:
        args.append(head)
    raw = _git(root, [*args, "--", "."], check=False)
    out = []
    for line in raw.splitlines():
        if head and line.startswith(head + ":"):
            line = line[len(head) + 1:]
        out.append(line)
    return out


def _declaring_files(st: GraphStore, root, head: str | None, files: list[str]) -> list[str]:
    """Files declaring the types a changed file names (PascalCase words: type hints, `new X`, `X::`), so a new file's
    calls into unchanged code resolve. The graph knows where each class / interface / trait is."""
    names: dict[str, None] = {}
    for f in files:
        c = _content(root, head, f)
        if c is None or len(c) > 400_000:
            continue
        for m in re.findall(rb"\b[A-Z][A-Za-z0-9_]{2,}\b", c):
            names[m.decode()] = None
            if len(names) >= 400:
                break
    if not names:
        return []
    found: dict[str, None] = {}
    keys = list(names)
    for i in range(0, len(keys), 200):
        chunk = keys[i:i + 200]
        q = ",".join("?" * len(chunk))
        for r in st.q(f"SELECT DISTINCT file FROM nodes WHERE name IN ({q}) AND kind IN "
                      "('class','interface','trait','enum','struct','component','composable') AND file IS NOT NULL", tuple(chunk)):
            found[r["file"]] = None
    return list(found)


def _neighbor_files(st: GraphStore, files: list[str]) -> list[str]:
    found: dict[str, None] = {}
    for i in range(0, len(files), 200):
        chunk = files[i:i + 200]
        q = ",".join("?" * len(chunk))
        rows = st.q(f"""
            WITH ids AS (SELECT id FROM nodes WHERE file IN ({q}))
            SELECT n.file FROM edges e JOIN nodes n ON n.id = e.dst WHERE e.src IN (SELECT id FROM ids) AND n.file IS NOT NULL
            UNION SELECT n.file FROM edges e JOIN nodes n ON n.id = e.src WHERE e.dst IN (SELECT id FROM ids) AND n.file IS NOT NULL
            UNION SELECT e.file FROM edges e WHERE e.dst IN (SELECT id FROM ids) AND e.file IS NOT NULL""", chunk)
        for r in rows:
            found[r[0]] = None
    return list(found)


def _key(graph_sha: str, head_sha: str, db: str, root: Path, rev: str | None, files: list[str]) -> str:
    h = hashlib.sha256()
    st = os.stat(db)
    h.update(f"{Path(db).resolve()}|{st.st_size}|{st.st_mtime_ns}|{graph_sha}|{head_sha}|{rev}".encode())
    try:
        from . import __version__
        h.update(__version__.encode())
    except ImportError:
        pass
    for f in files:
        c = _content(root, rev, f)
        h.update(f.encode() + b"\0" + (hashlib.sha256(c).digest() if c is not None else b"-"))
    return h.hexdigest()[:12]


def overlay_dir() -> Path:
    from .core import cache
    return cache.subdir("overlay", create=True)


def _toplevel(path) -> Path | None:
    out = _git(path, ["rev-parse", "--show-toplevel"], check=False).strip()
    return Path(out).resolve() if out else None


def default_root(meta_root: str | None, cwd: str | None = None) -> str:
    """The checkout to diff and overlay when no --root is given: the one the command runs in. The graph's own recorded
    root is used only when it lies inside that checkout (a subproject), or when the command does not run in a
    checkout at all. A graph built elsewhere (CI, another clone or worktree) must not hide this checkout's changes."""
    cwd = str(Path(cwd or os.getcwd()).resolve())
    here = _toplevel(cwd)
    if here is None:
        return meta_root if meta_root and os.path.isdir(meta_root) else cwd
    if meta_root and os.path.isdir(meta_root):
        mr = Path(meta_root).resolve()
        if mr == here or here in mr.parents:
            return str(mr)
    return str(here)


def uncommitted(root, files: list[str]) -> int:
    """How many of `files` differ from HEAD in the working tree or index, or are untracked."""
    raw = _git(root, ["status", "--porcelain", "-z", "--untracked-files=all", "--", "."], check=False)
    top = _toplevel(root)
    rel = Path(root).resolve().relative_to(top) if top and top != Path(root).resolve() else None
    dirty = set()
    for ent in raw.split("\0"):
        if len(ent) > 3 and ent[2] == " ":
            p = ent[3:]
            if rel is not None:
                p = os.path.relpath(p, str(rel)) if p.startswith(str(rel) + "/") else p
            dirty.add(p)
    return sum(1 for f in files if f in dirty)


def build(db: str, root=None, head: str | None = None, *, quiet: bool = False) -> dict:
    """Overlay DB for `db` at `head` (None: the working tree). Returns {db, files, context, seconds, cached}.
    Raises OverlayError when it cannot be built (no recorded commit, not a checkout, index failure)."""
    from .fresh import graph_commit
    t0 = time.time()
    if not os.path.isfile(db) or os.path.getsize(db) == 0:
        raise OverlayError(f"no graph at {db}")
    st = GraphStore(db)
    meta = st.meta() or {}
    if meta.get("repos"):
        return _build_linked(db, meta, root, head, quiet, t0)
    root = Path(root or default_root(meta.get("root"))).resolve()
    graph_sha = graph_commit(st, db)
    if not graph_sha:
        raise OverlayError("the graph has no recorded commit")
    if not _git(root, ["rev-parse", "--verify", "--quiet", f"{graph_sha}^{{commit}}"], check=False).strip():
        raise OverlayError(f"the graph commit {graph_sha[:8]} is not in this checkout")
    head_sha = _git(root, ["rev-parse", "--verify", f"{head or 'HEAD'}^{{commit}}"]).strip()
    files = changed_files(root, graph_sha, head)
    key = _key(graph_sha, head_sha, db, root, head, files)
    out_dir = overlay_dir() / f"{graph_sha[:8]}-{head_sha[:8]}-{key}"
    merged = out_dir / "graph.db"
    dirty = uncommitted(root, files) if head is None else 0
    if merged.is_file() and (out_dir / "ok").is_file():
        info = json.loads((out_dir / "ok").read_text())
        info.update(db=str(merged), seconds=round(time.time() - t0, 2), cached=True, uncommitted=dirty, root=str(root))
        _report(info, quiet)
        return info
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        info = _build(st, meta, db, root, graph_sha, head, head_sha, files, out_dir, merged)
    except OverlayError:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    except Exception as ex:          # noqa: BLE001 - any extractor / SQLite failure: fall back, never a full rebuild
        shutil.rmtree(out_dir, ignore_errors=True)
        raise OverlayError(f"{type(ex).__name__}: {ex}") from ex
    finally:
        st.db.close()
    (out_dir / "ok").write_text(json.dumps(info))
    info.update(db=str(merged), seconds=round(time.time() - t0, 2), cached=False, uncommitted=dirty, root=str(root))
    _report(info, quiet)
    return info


def _report(info: dict, quiet: bool) -> None:
    if not quiet:
        print(f"cg: overlay {len(info['files'])} changed file(s), {info['context']} context file(s), "
              f"{info['seconds']:.2f}s{' (cached)' if info.get('cached') else ''}", file=sys.stderr)
        if info.get("uncommitted"):
            print(f"cg: overlay includes {info['uncommitted']} uncommitted/untracked file(s)", file=sys.stderr)


def _member_root(db: str) -> Path | None:
    try:
        s = GraphStore(db)
        try:
            r = (s.meta() or {}).get("root")
        finally:
            s.db.close()
        return Path(r).resolve() if r else None
    except Exception:  # noqa: BLE001
        return None


def _remote_name(root: Path) -> str | None:
    url = _git(root, ["config", "--get", "remote.origin.url"], check=False).strip()
    if not url:
        return None
    return re.sub(r"\.git$", "", url.rstrip("/")).rsplit("/", 1)[-1].rsplit(":", 1)[-1] or None


def pick_member(meta: dict, root: Path) -> str:
    """The member of a linked graph whose checkout `root` is: its recorded root (the same directory, or root inside
    it), else the member named like the checkout's directory or its origin remote."""
    repos = list(meta.get("repos") or [])
    sources = meta.get("sources") or {}
    roots = {r: _member_root(sources[r]) if sources.get(r) else None for r in repos}
    for r in repos:
        rr = roots[r]
        if rr is not None and (root == rr or rr in root.parents):
            return r
    names = {root.name}
    rn = _remote_name(root)
    if rn:
        names.add(rn)
    for r in repos:
        if r in names:
            return r
    known = ", ".join(f"{r} ({roots[r] or 'no recorded root'})" for r in repos)
    raise OverlayError(f"the checkout {root} is no member of this linked graph; members: {known}")


def _build_linked(db: str, meta: dict, root, head, quiet: bool, t0: float) -> dict:
    """A linked graph: overlay the member whose checkout `root` is, then link it again with the other members as they
    are, so cross-repo edges (client calls -> routes) to unchanged code are kept and new code is linked too."""
    from .link import link, link_many
    root = Path(root or default_root(None)).resolve()
    member = pick_member(meta, root)
    sources = meta.get("sources") or {}
    src = sources.get(member)
    if not src or not os.path.isfile(src):
        raise OverlayError(f"the member graph of {member} is missing ({src}); re-run `cg link` with it")
    inner = build(src, root, head, quiet=True)
    repos = list(meta["repos"])
    h = hashlib.sha256(f"{Path(db).resolve()}|{os.stat(db).st_mtime_ns}|{inner['db']}|{member}".encode())
    for r in repos:
        if r != member and sources.get(r) and os.path.isfile(sources[r]):
            s = os.stat(sources[r])
            h.update(f"|{r}:{sources[r]}:{s.st_size}:{s.st_mtime_ns}".encode())
    out_dir = overlay_dir() / f"linked-{member[:20]}-{h.hexdigest()[:12]}"
    merged = out_dir / "graph.db"
    info = {k: v for k, v in inner.items() if k not in ("db", "seconds", "cached")}
    info.update(member=member, root=str(root))
    if not (merged.is_file() and (out_dir / "ok").is_file()):
        shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir(parents=True)
        paths = {r: (inner["db"] if r == member else sources.get(r)) for r in repos}
        missing = [r for r, p in paths.items() if not p or not os.path.isfile(p)]
        if missing:
            shutil.rmtree(out_dir, ignore_errors=True)
            raise OverlayError(f"member graph(s) missing: {', '.join(missing)}; re-run `cg link`")
        roles = meta.get("repo_roles") or {}
        tmp = str(merged) + ".tmp"
        try:
            if roles and all(r in roles for r in repos):
                link_many([(r, paths[r], roles[r]) for r in repos], tmp, allow=meta.get("link_allow") or None,
                          clients=meta.get("link_clients") or "all")
            elif len(repos) == 2:
                be, fe = repos
                link(paths[be], paths[fe], tmp, be, fe)
            else:
                link_many([(r, paths[r], "both") for r in repos], tmp)
        except Exception as ex:  # noqa: BLE001 - fall back to the graph without the overlay
            shutil.rmtree(out_dir, ignore_errors=True)
            raise OverlayError(f"re-linking {member} failed: {ex}") from None
        os.replace(tmp, merged)
        (out_dir / "ok").write_text(json.dumps({k: v for k, v in info.items() if k != "uncommitted"}))
        cached = False
    else:
        cached = True
    info.update(db=str(merged), seconds=round(time.time() - t0, 2), cached=cached)
    if not quiet:
        print(f"cg: overlay {len(info.get('files') or [])} changed file(s) in {member}, re-linked with "
              f"{len(repos) - 1} other member(s), {info['seconds']}s" + (" (cached)" if cached else ""), file=sys.stderr)
        if info.get("uncommitted"):
            print(f"cg: overlay includes {info['uncommitted']} uncommitted/untracked file(s)", file=sys.stderr)
    return info


def _build(st, meta, db, root: Path, graph_sha, head, head_sha, files, out_dir: Path, merged: Path) -> dict:
    from .indexer import index_project
    if os.environ.get("CG_OVERLAY_FAIL"):          # tests: force the fallback path
        raise OverlayError("CG_OVERLAY_FAIL is set")
    present = [f for f in files if _content(root, head, f) is not None]
    names = _added_names(root, graph_sha, head)
    context = []
    for f in _neighbor_files(st, files) + _grep_files(root, names, head) + _declaring_files(st, root, head, present):
        if f not in files and f not in context:
            context.append(f)
    context = context[:MAX_CONTEXT]
    src = out_dir / "src"
    wanted = list(dict.fromkeys(present + context + [m for m in MANIFESTS]))
    from .l10n import catalog_rels, looks_like_i18n_source
    if any(looks_like_i18n_source(f) for f in files):
        for rel in catalog_rels(root):
            if rel not in wanted:
                wanted.append(rel)
    for rel in list(wanted):
        if rel.endswith(".py"):                       # Python packages resolve imports through their __init__.py
            parent = Path(rel).parent
            while str(parent) not in ("", "."):
                wanted.append(str(parent / "__init__.py"))
                parent = parent.parent
    for rel in dict.fromkeys(wanted):
        c = _content(root, head, rel)
        if c is None:
            continue
        dest = src / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(c)
    odb = out_dir / "overlay.db"
    if present:
        index_project(src, odb, meta.get("project") or root.name, redact_salt=meta.get("redact_salt"))
    else:
        GraphStore.create(odb).db.close()
    # copy the main graph, then replace the changed files
    srcdb = sqlite3.connect(db)
    dst = sqlite3.connect(merged)
    with dst:
        srcdb.backup(dst)
    srcdb.close()
    _merge(dst, odb, files, context)
    meta_over = {"graph": graph_sha, "head": head_sha, "rev": head, "files": files, "context": len(context)}
    dst.execute("INSERT OR REPLACE INTO meta VALUES ('overlay', ?)", (json.dumps(meta_over),))
    dst.commit()
    dst.close()
    shutil.rmtree(src, ignore_errors=True)
    try:
        odb.unlink()
    except OSError:
        pass
    return {"files": files, "context": len(context), "graph": graph_sha, "head": head_sha}


def _merge(db: sqlite3.Connection, odb: Path, files: list[str], context: list[str]) -> None:
    db.execute("ATTACH DATABASE ? AS ov", (str(odb),))
    db.execute("CREATE TEMP TABLE ch(file TEXT PRIMARY KEY)")
    db.executemany("INSERT OR IGNORE INTO ch VALUES (?)", [(f,) for f in files])
    db.execute("CREATE TEMP TABLE gone AS SELECT id, fqn, kind FROM main.nodes WHERE file IN (SELECT file FROM ch)")
    db.execute("DELETE FROM main.edges WHERE file IN (SELECT file FROM ch) OR src IN (SELECT id FROM gone)")
    db.execute("DELETE FROM main.nodes WHERE file IN (SELECT file FROM ch)")
    db.execute("INSERT OR REPLACE INTO main.nodes SELECT * FROM ov.nodes WHERE file IN (SELECT file FROM ch)")
    db.execute("INSERT OR IGNORE INTO main.nodes SELECT * FROM ov.nodes WHERE file IS NULL")
    db.execute("CREATE TEMP TABLE fresh AS SELECT id FROM ov.nodes WHERE file IN (SELECT file FROM ch)")
    db.execute("""INSERT INTO main.edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate)
        SELECT e.src, e.dst, e.kind, e.file, e.line, e.confidence, e.conf_rank, e.attrs, e.gate FROM ov.edges e
        WHERE (e.file IN (SELECT file FROM ch) OR e.src IN (SELECT id FROM fresh) OR e.dst IN (SELECT id FROM fresh))
          AND NOT EXISTS (SELECT 1 FROM main.edges m WHERE m.src = e.src AND m.dst = e.dst AND m.kind = e.kind
                          AND coalesce(m.file, '') = coalesce(e.file, '') AND coalesce(m.line, -1) = coalesce(e.line, -1))""")
    # an unchanged file's edge into a symbol that moved (its id names the file) follows the FQN to the new node
    moved = db.execute("""SELECT g.id, n.id FROM gone g JOIN main.nodes n ON n.fqn = g.fqn AND n.kind = g.kind
                          WHERE g.fqn IS NOT NULL AND g.id NOT IN (SELECT id FROM main.nodes) AND n.id != g.id""").fetchall()
    seen = set()
    for old, new in moved:
        if old in seen:
            continue
        seen.add(old)
        db.execute("UPDATE main.edges SET dst=? WHERE dst=?", (new, old))
    db.execute("DELETE FROM main.edges WHERE dst IN (SELECT id FROM gone) AND dst NOT IN (SELECT id FROM main.nodes)")
    db.execute("DELETE FROM main.node_entry WHERE node_id IN (SELECT id FROM gone)")
    try:
        db.execute("INSERT OR IGNORE INTO main.node_entry SELECT * FROM ov.node_entry WHERE node_id IN (SELECT id FROM fresh)")
    except sqlite3.OperationalError:
        pass
    db.commit()
    db.execute("DETACH DATABASE ov")
