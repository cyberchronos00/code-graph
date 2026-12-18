"""YAML repo registry for a shared multi-repo cg MCP server (``cg-mcp --registry FILE``).

    default: api
    repos:
      api:
        root: /srv/api
        db: /srv/graphs/api.db
      web:
        root: /srv/web
        db: /srv/graphs/web.db
        linked: /srv/graphs/web+api.db     # optional: also served as the repo "web+linked"
      fetched:
        root: /srv/fetched
        source: /srv/fetched-graphs/fetched.db   # a cg-fetch source: the db file it provides

``repos`` may also be a list of mappings with a ``name`` key. Relative paths are resolved against the
registry file's directory. The result is the same Registry the TOML graph registry builds.
"""
from __future__ import annotations

from pathlib import Path

from .mcp_graphs import GraphEntry, GraphError, Registry, roots_from_db


def _path(base: Path, value) -> Path:
    p = Path(str(value)).expanduser()
    return p if p.is_absolute() else (base / p)


def load_yaml_registry(path: Path | str) -> Registry:
    import yaml
    path = Path(path).expanduser()
    if not path.is_file():
        raise GraphError(f"repo registry not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as ex:
        raise GraphError(f"cannot read repo registry {path}: {ex}") from ex
    if not isinstance(data, dict):
        raise GraphError(f"{path}: expected a mapping with 'repos'")
    repos = data.get("repos")
    items: list[tuple[str, dict]] = []
    if isinstance(repos, dict):
        for name, body in repos.items():
            items.append((str(name), body if isinstance(body, dict) else {"db": body} if isinstance(body, str) else {}))
    elif isinstance(repos, list):
        for i, body in enumerate(repos):
            if not isinstance(body, dict) or not body.get("name"):
                raise GraphError(f"{path}: repos item {i} needs a name")
            items.append((str(body["name"]), body))
    else:
        raise GraphError(f"{path}: 'repos' must be a mapping of name -> settings, or a list with names")
    base = path.parent
    entries: list[GraphEntry] = []
    seen: set[str] = set()
    marked_default = None
    for name, body in items:
        db = body.get("db") or body.get("source")
        if not db:
            raise GraphError(f"{path}: repo {name!r} needs 'db' (or 'source')")
        root = body.get("root")
        roots = [_path(base, root).resolve()] if root else []
        if not roots and isinstance(body.get("roots"), list):
            roots = [_path(base, r).resolve() for r in body["roots"]]
        dbp = _path(base, db).resolve()
        if not roots:
            roots = roots_from_db(dbp)
        if name in seen:
            raise GraphError(f"{path}: repo {name!r} is listed twice")
        seen.add(name)
        tools = body.get("tools")
        entries.append(GraphEntry(name=name, db=dbp, roots=roots, default=bool(body.get("default")),
                                  tools=str(tools) if isinstance(tools, str) and tools else None))
        if body.get("default"):
            marked_default = name
        if body.get("linked"):
            lname = f"{name}+linked"
            if lname not in seen:
                seen.add(lname)
                lp = _path(base, body["linked"]).resolve()
                entries.append(GraphEntry(name=lname, db=lp, roots=roots_from_db(lp) or roots))
    if not entries:
        raise GraphError(f"{path}: no repos registered")
    default = data.get("default")
    default = str(default) if isinstance(default, str) and default else marked_default
    if default and default not in seen:
        raise GraphError(f"{path}: default {default!r} is not a registered repo; repos: {', '.join(e.name for e in entries)}")
    return Registry(entries=entries, default=default or entries[0].name, source=str(path))
