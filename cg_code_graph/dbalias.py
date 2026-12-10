"""Graph DB aliases from `.cg.yaml`:

    dbs:
      front: out/graph.db
      api: ~/.cache/cg/api/graph.db
      linked: out/front+api.db
    default_db: linked

`--db api` (CLI) or `db="api"` (MCP) picks one; `default_db` is what a command without `--db` uses. Paths are relative
to the repo root; `~` and `$VARS` are expanded. A miss in one graph can be looked up in the others (`elsewhere`)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def repo_root(start: str | Path | None = None) -> Path:
    start = Path(start or os.getcwd()).resolve()
    try:
        top = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        top = ""
    return Path(top) if top else start


def _cfg(root: Path) -> dict:
    from .config import ConfigError, load
    try:
        return load(root) or {}
    except ConfigError:
        return {}


def aliases(root: str | Path | None = None, cfg: dict | None = None) -> dict[str, str]:
    """alias -> absolute path (may not exist)."""
    root = Path(root) if root else repo_root()
    cfg = _cfg(root) if cfg is None else cfg
    out = {}
    for name, p in (cfg.get("dbs") or {}).items():
        p = os.path.expandvars(os.path.expanduser(p))
        out[name] = str((root / p).resolve()) if not os.path.isabs(p) else str(Path(p).resolve())
    return out


def default(root: str | Path | None = None) -> str | None:
    """The default_db path, or None."""
    root = Path(root) if root else repo_root()
    cfg = _cfg(root)
    d = cfg.get("default_db")
    return aliases(root, cfg).get(d) if d else None


def resolve(value: str | None, root: str | Path | None = None) -> str | None:
    """An alias -> its path; anything else unchanged."""
    if not value:
        return value
    a = aliases(root)
    return a.get(value, value)


def name_of(path: str, root: str | Path | None = None) -> str | None:
    try:
        rp = str(Path(path).resolve())
    except OSError:
        return None
    return next((n for n, p in aliases(root).items() if p == rp), None)


def elsewhere(spec: str, current: str, root: str | Path | None = None, mode: str = "resolve") -> list[str]:
    """Other aliases whose graph has `spec` (resolve_targets; mode "search": a name substring)."""
    from . import query as Q
    from .core.store import GraphStore
    cur = str(Path(current).resolve()) if current else ""
    hits = []
    for name, path in aliases(root).items():
        if path == cur or not os.path.isfile(path) or os.path.getsize(path) == 0:
            continue
        try:
            st = GraphStore(path)
            try:
                if mode == "search":
                    found = st.q("SELECT 1 FROM nodes WHERE name LIKE ? OR fqn LIKE ? LIMIT 1", (f"%{spec}%", f"%{spec}%"))
                else:
                    found = Q.resolve_targets(st, spec)
            finally:
                st.db.close()
        except Exception:  # noqa: BLE001 - a hint, never an error
            continue
        if found:
            hits.append(name)
    return hits


def hint(spec: str, current: str, root=None, mode: str = "resolve", flag: str = "--db") -> str:
    hits = elsewhere(spec, current, root, mode)
    if not hits:
        return ""
    here = name_of(current, root) or "this graph"
    use = " or ".join(f"{flag} {h}" if flag == "--db" else f'db="{h}"' for h in hits)
    return f"hint: {spec!r} is not in {here}; found in {', '.join(hits)} (use {use})"
