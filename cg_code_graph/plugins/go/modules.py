"""Go module and workspace layout: go.mod `module` paths, go.work `use` directories.

A file's canonical package is the module path plus the directory relative to that go.mod.
Without a go.mod the directory path from the indexed root is the package name.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

_MODULE = re.compile(r"(?m)^[ \t]*module[ \t]+(\S+)")
_USE_BLOCK = re.compile(r"(?ms)^[ \t]*use[ \t]*\((.*?)\)")
_USE_ONE = re.compile(r"(?m)^[ \t]*use[ \t]+(\S+)")
_COMMENT = re.compile(r"//.*?$|/\*.*?\*/", re.S | re.M)


def _strip_comments(text: str) -> str:
    return _COMMENT.sub("", text)


def parse_go_mod(path: Path) -> str | None:
    """The module path of a go.mod file, or None when it has no `module` line."""
    try:
        text = _strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    m = _MODULE.search(text)
    if not m:
        return None
    return m.group(1).strip().strip('"')


def parse_go_work(path: Path) -> list[str]:
    """Directories listed by `use` in a go.work file, relative to the file's directory."""
    try:
        text = _strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return []
    found: list[str] = []
    for block in _USE_BLOCK.findall(text):
        for line in block.splitlines():
            tok = line.strip().strip('"')
            if tok and not tok.startswith("//"):
                found.append(tok)
    for m in _USE_ONE.finditer(text):
        tok = m.group(1).strip().strip('"')
        if tok and tok != "(":
            found.append(tok)
    # keep order, drop duplicates
    return list(dict.fromkeys(found))


def find_go_mods(root: Path) -> dict[str, str]:
    """Relative directory ('' for the root) -> module path, for every go.mod under root."""
    out: dict[str, str] = {}
    root = Path(root)
    work = root / "go.work"
    hinted: list[Path] = [root]
    if work.is_file():
        for rel in parse_go_work(work):
            hinted.append((root / rel).resolve())
    seen: set[Path] = set()
    for base in hinted:
        if not base.is_dir():
            continue
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in (".git", "vendor", "node_modules") and not d.startswith(".")]
            if "go.mod" not in fn:
                continue
            p = Path(dp)
            if p in seen:
                continue
            seen.add(p)
            mod = parse_go_mod(p / "go.mod")
            if not mod:
                continue
            try:
                rel = p.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                continue
            out["" if rel == "." else rel] = mod
    # also pick up nested go.mod files the workspace did not list
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in (".git", "vendor", "node_modules") and not d.startswith(".")]
        if "go.mod" not in fn:
            continue
        p = Path(dp)
        try:
            rel = p.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        key = "" if rel == "." else rel
        if key not in out:
            mod = parse_go_mod(p / "go.mod")
            if mod:
                out[key] = mod
    return out


def package_of(rel_file: str, modules: dict[str, str]) -> str:
    """Canonical package path for a repo-relative `.go` file."""
    directory = str(Path(rel_file).parent).replace(os.sep, "/")
    if directory == ".":
        directory = ""
    best = None
    for mod_dir, mod_path in modules.items():
        if mod_dir == "":
            if best is None or best[0] == "":
                best = (mod_dir, mod_path)
            continue
        if directory == mod_dir or directory.startswith(mod_dir + "/"):
            if best is None or len(mod_dir) > len(best[0]):
                best = (mod_dir, mod_path)
    if best is None:
        return directory or Path(rel_file).stem
    mod_dir, mod_path = best
    rest = directory[len(mod_dir):].lstrip("/") if mod_dir else directory
    return f"{mod_path}/{rest}" if rest else mod_path


def import_alias(path: str) -> str:
    """Default local name of an import path: the last segment, without a `.vN` suffix."""
    last = path.rstrip("/").rsplit("/", 1)[-1]
    if last.startswith("v") and last[1:].isdigit() and "/" in path:
        prev = path.rstrip("/").rsplit("/", 2)
        if len(prev) >= 2:
            return prev[-2]
    return last
