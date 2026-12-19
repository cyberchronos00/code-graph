"""sqlc.yaml and `-- name:` query files. Generated `*.sql.go` carries the Code generated banner."""
from __future__ import annotations

import re
from pathlib import Path

NAME = re.compile(r"(?m)^[ \t]*--[ \t]*name:[ \t]*(\w+)[ \t]+:(\w+)")


def _load_yaml(path: Path) -> dict:
    try:
        import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace")) or {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        out = []
        for x in v:
            if isinstance(x, str):
                out.append(x)
            elif isinstance(x, dict) and x.get("queries"):
                out.extend(_as_list(x.get("queries")))
        return out
    return []


def find_configs(root: Path) -> list[Path]:
    out = []
    for name in ("sqlc.yaml", "sqlc.yml", "sqlc.json"):
        p = root / name
        if p.is_file():
            out.append(p)
    for p in root.rglob("sqlc.y*ml"):
        if p not in out and "vendor" not in p.parts:
            out.append(p)
    return out


def packages(root: Path) -> list[dict]:
    """[{package, out, queries: [paths], engine}] from sqlc v1 `packages` or v2 `sql`."""
    found = []
    for cfg in find_configs(root):
        data = _load_yaml(cfg) if cfg.suffix != ".json" else {}
        base = cfg.parent
        if data.get("packages"):
            for pkg in data["packages"]:
                if not isinstance(pkg, dict):
                    continue
                found.append({
                    "package": pkg.get("name") or Path(pkg.get("path") or "store").name,
                    "out": pkg.get("path") or pkg.get("out") or ".",
                    "queries": _as_list(pkg.get("queries")),
                    "base": base,
                })
        for block in data.get("sql") or []:
            if not isinstance(block, dict):
                continue
            gen = ((block.get("gen") or {}).get("go") or {}) if isinstance(block.get("gen"), dict) else {}
            found.append({
                "package": gen.get("package") or Path(gen.get("out") or "store").name,
                "out": gen.get("out") or ".",
                "queries": _as_list(block.get("queries")),
                "base": base,
            })
    return found


def query_files(root: Path, spec: dict) -> list[Path]:
    base: Path = spec["base"]
    out = []
    for q in spec.get("queries") or []:
        p = (base / q).resolve()
        try:
            p.relative_to(root.resolve())
        except ValueError:
            continue
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out.extend(sorted(p.glob("*.sql")))
    return out


def parse_queries(path: Path) -> list[dict]:
    """[{name, cmd, sql, line}] from one query file."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    matches = list(NAME.finditer(text))
    out = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sql = text[start:end]
        line = text[:m.start()].count("\n") + 1
        out.append({"name": m.group(1), "cmd": m.group(2).lower(), "sql": sql, "line": line})
    return out
