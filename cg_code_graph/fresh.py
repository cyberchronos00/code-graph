"""Per-result freshness: which files changed since the graph's commit.

A hit whose file changed between the commit the graph was built from and the checkout (HEAD plus the working tree
and untracked files) is marked `stale: re-read` in text and `"stale": true` in JSON, unless an overlay re-indexed
that file. Other hits stay unmarked: they are current. Nothing is marked when the root is not a git checkout, the
graph's commit is unknown or not in the checkout, or the graph combines several repositories.

The changed-file set costs one `git diff --name-only` and one `git ls-files -o`, cached per process for a short TTL
(CG_STALE_TTL seconds, default 5) keyed by the root and the graph commit.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

_CACHE: dict[tuple, tuple[float, frozenset | None]] = {}
STALE_TEXT = "stale: re-read"


def _ttl() -> float:
    try:
        return float(os.environ.get("CG_STALE_TTL", "5"))
    except ValueError:
        return 2.0


def _git(root, args) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", *args],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _member_commit(st, db, root) -> str | None:
    """A linked graph records one commit per member: the commit of the member whose checkout `root` is."""
    try:
        from .overlay import pick_member
        meta = st.meta() or {}
        member = pick_member(meta, Path(root).resolve())
        return (meta.get("commit") or {}).get(member)
    except Exception:  # noqa: BLE001 - not a member checkout: unknown
        return None


def graph_commit(st, db=None, root_hint=None) -> str | None:
    """The commit recorded at index time: meta `commit` (one repo of a linked DB when it has one), else `.cg-head`."""
    meta = st.meta() or {}
    gh = meta.get("git_head")
    if isinstance(gh, str) and gh:
        return gh
    c = meta.get("commit")
    if isinstance(c, dict):
        vals = [v for v in c.values() if v]
        c = vals[0] if len(vals) == 1 else None
        if c is None and len(vals) > 1 and root_hint:
            c = _member_commit(st, db, root_hint)
    if c:
        return str(c)
    if db is None:
        return None
    try:
        from .mcp_graphs import read_cg_head
        return read_cg_head(Path(db))[0]
    except Exception:          # noqa: BLE001 - a missing / unreadable stamp means unknown
        return None


def changed_since(root, graph_sha: str | None) -> frozenset | None:
    """Root-relative files that differ between `graph_sha` and the checkout (working tree, index, untracked).
    None when marks do not apply (no commit, not a checkout, commit not found)."""
    if not graph_sha or not root or not Path(root).is_dir():
        return None
    key = (str(Path(root).resolve()), graph_sha)
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _ttl():
        return hit[1]
    out: frozenset | None = None
    diff = _git(root, ["diff", "--relative", "--name-only", "--no-renames", "-z", graph_sha, "--"])
    if diff is not None:
        extra = _git(root, ["ls-files", "-o", "--exclude-standard", "-z"]) or ""
        out = frozenset(p for p in (diff + extra).split("\0") if p)
    _CACHE[key] = (now, out)
    return out


def _root(meta: dict) -> str | None:
    from .overlay import default_root
    return default_root(meta.get("root"))


def stale_set(st, db=None, root=None) -> frozenset | None:
    """Files to mark for this graph: changed since its commit, minus what an overlay re-indexed."""
    meta = st.meta() or {}
    if meta.get("repos"):
        return None
    root = root or _root(meta)
    files = changed_since(root, graph_commit(st, db))
    if files is None:
        return None
    covered = set(((meta.get("overlay") or {}).get("files")) or [])
    return frozenset(f for f in files if f not in covered)


def mark_obj(obj, stale: frozenset | None):
    """Set `"stale": true` on every dict whose `file` (or `at` = `file:line`) is in `stale`. Returns obj."""
    if not stale:
        return obj
    if isinstance(obj, dict):
        f = obj.get("file")
        if not isinstance(f, str) and isinstance(obj.get("at"), str):
            f = obj["at"].rsplit(":", 1)[0]
        if isinstance(f, str) and f in stale:
            obj["stale"] = True
        for v in obj.values():
            if isinstance(v, (dict, list)):
                mark_obj(v, stale)
    elif isinstance(obj, list):
        for v in obj:
            mark_obj(v, stale)
    return obj


def _pattern(stale: frozenset):
    if not stale:
        return None
    alts = sorted(stale, key=len, reverse=True)
    return re.compile(r"(?<![\w/.\-])(?:" + "|".join(re.escape(p) for p in alts) + r")(?=[:\s)\],]|$)")


def mark_text(txt: str, stale: frozenset | None) -> str:
    """Append `stale: re-read` to each line that names a stale file (as `path`, `path:line`)."""
    if not stale or not isinstance(txt, str):
        return txt
    rx = _pattern(stale)
    out = []
    for line in txt.split("\n"):
        if STALE_TEXT not in line and rx.search(line):
            line = line.rstrip() + "  " + STALE_TEXT
        out.append(line)
    return "\n".join(out)


def freshness(st, db=None, root=None) -> dict:
    """Small freshness object for replies: graph commit, checkout HEAD, files changed, overlay coverage."""
    meta = st.meta() or {}
    root = root or _root(meta)
    g = graph_commit(st, db)
    head = (_git(root, ["rev-parse", "HEAD"]) or "").strip() if root and Path(root).is_dir() else ""
    files = changed_since(root, g) if not meta.get("repos") else None
    ov = meta.get("overlay") or {}
    stale = stale_set(st, db, root)
    out = {"graph": g, "head": head or None, "status": "unknown" if files is None else ("ok" if not stale else "behind"),
           "changed_files": len(files or ()), "stale_files": len(stale or ()),
           **({"overlay_files": len(ov.get("files") or [])} if ov else {})}
    if db:
        try:
            from .freshness import concise, inspect
            extra = concise(inspect(db, root))
            for k in ("git_head", "git_ref", "indexed_at", "dirty", "added", "deleted", "untracked"):
                if extra.get(k) is not None:
                    out[k] = extra[k]
            if extra.get("status") in ("fresh", "stale") and out["status"] == "unknown":
                out["status"] = "ok" if extra["status"] == "fresh" else "behind"
                out["changed_files"] = extra.get("changed_files") or 0
        except Exception:  # noqa: BLE001
            pass
    return out
