"""Picklable per-file Python parse worker. Kept small so spawn workers do not import the plugin."""
from __future__ import annotations

import ast
import re
from pathlib import Path

MAX_FILE_BYTES = 1_500_000
# PEP 758 (Python 3.14): `except A, B:` without parentheses. Older interpreters reject it; the parenthesized form
# has the same meaning, so a file that fails only on this is re-parsed with the parentheses added (same line numbers).
PEP758_EXCEPT = re.compile(r"(?m)^(\s*except\*?\s+)([A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)+)(\s*:)")


def parse_source(src: str, filename: str = "<unknown>") -> ast.Module:
    try:
        return ast.parse(src, filename=filename)
    except SyntaxError:
        fixed = PEP758_EXCEPT.sub(r"\1(\2)\3", src)
        if fixed == src:
            raise
        return ast.parse(fixed, filename=filename)


def parse_python_file(payload: tuple) -> dict:
    """Parse one Python file. Top-level so a process pool can pickle it."""
    root, rel, skip_migrations = payload
    parts = Path(rel).parts
    if skip_migrations and "migrations" in parts[:-1]:
        return {"rel": rel, "kind": "excluded"}
    p = Path(root) / rel
    try:
        if p.stat().st_size > MAX_FILE_BYTES:
            return {"rel": rel, "kind": "oversize"}
        src = p.read_text(encoding="utf-8", errors="replace")
        tree = parse_source(src, rel)
    except (SyntaxError, ValueError, RecursionError, OSError) as ex:
        return {"rel": rel, "kind": "error",
                "error": f"{type(ex).__name__}: {getattr(ex, 'msg', str(ex))}",
                "line": getattr(ex, "lineno", None),
                "end_line": getattr(ex, "end_lineno", None)}
    return {"rel": rel, "kind": "ok", "tree": tree}
