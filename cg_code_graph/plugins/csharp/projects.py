"""`.sln` / `.slnx` / `.csproj` discovery and project-reference module boundaries."""
from __future__ import annotations

import os
import re
from pathlib import Path

from ...core.fsutil import keep_file
from ...core.paths import rules as path_rules

PROJ_MARKERS = (".sln", ".slnx", ".csproj")
_PROJ_REF = re.compile(r'<ProjectReference\s+Include\s*=\s*"([^"]+)"', re.I)
_SLN_PROJ = re.compile(r'Project\("[^"]+"\)\s*=\s*"[^"]*"\s*,\s*"([^"]+\.csproj)"', re.I)
_SLNX_PROJ = re.compile(r'<Project\s+Path\s*=\s*"([^"]+\.csproj)"', re.I)


def source_projects(root: Path, project=None) -> list[str]:
    """Repo-relative `.csproj` paths, skipping `bin` / `obj` and the language skip list."""
    rules = path_rules(project, "csharp")
    out = []
    for dp, dn, fn in os.walk(root):
        rd = os.path.relpath(dp, root).replace(os.sep, "/")
        rd = "" if rd == "." else rd
        dn[:] = sorted(rules.prune(rd, dn, dot=True))
        for f in sorted(fn):
            if f.endswith(".csproj"):
                rel = f"{rd}/{f}" if rd else f
                if keep_file(os.path.join(dp, f)) and not rules.excluded(rel):
                    out.append(rel)
    return out


def marker_files(root: Path) -> list[str]:
    """Root `.sln` / `.slnx` / `.csproj` names, plus one directory down."""
    found = []
    for name in sorted(os.listdir(root) if root.is_dir() else []):
        if name.endswith(PROJ_MARKERS):
            found.append(name)
    try:
        for child in root.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            for name in sorted(os.listdir(child)):
                if name.endswith(PROJ_MARKERS):
                    found.append(f"{child.name}/{name}")
    except OSError:
        pass
    return found


def project_references(root: Path, rel: str) -> list[str]:
    """`.csproj` paths this project references, repo-relative when they stay inside `root`."""
    path = root / rel
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    base = path.parent
    out = []
    for m in _PROJ_REF.finditer(text):
        raw = m.group(1).replace("\\", "/")
        target = (base / raw).resolve()
        try:
            out.append(str(target.relative_to(root.resolve())).replace(os.sep, "/"))
        except ValueError:
            continue
    return out


def solution_projects(root: Path) -> list[str]:
    """`.csproj` paths named by a root `.sln` or `.slnx`."""
    out = []
    for name in sorted(os.listdir(root) if root.is_dir() else []):
        path = root / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if name.endswith(".sln"):
            for m in _SLN_PROJ.finditer(text):
                out.append(m.group(1).replace("\\", "/"))
        elif name.endswith(".slnx"):
            for m in _SLNX_PROJ.finditer(text):
                out.append(m.group(1).replace("\\", "/"))
    return out


def module_of(rel: str, projects: list[str]) -> str | None:
    """The nearest enclosing `.csproj` directory (`.` for a root project)."""
    best = None
    best_len = -1
    file_dir = str(Path(rel).parent).replace("\\", "/")
    if file_dir == ".":
        file_dir = ""
    for proj in projects:
        d = str(Path(proj).parent).replace("\\", "/")
        if d == ".":
            d = ""
        if file_dir == d or (d and file_dir.startswith(d + "/")) or d == "":
            if len(d) > best_len:
                best, best_len = (d or "."), len(d)
    return best


def index_target(root: Path, override: str | None = None) -> Path | None:
    """The `.sln` / `.slnx` / `.csproj` scip-dotnet should index."""
    if override:
        p = Path(override)
        cand = p if p.is_absolute() else root / p
        return cand if cand.exists() else None
    sln = sorted(root.glob("*.sln")) + sorted(root.glob("*.slnx"))
    if sln:
        return sln[0]
    csproj = sorted(root.glob("*.csproj"))
    if csproj:
        return csproj[0]
    nested = source_projects(root)
    return (root / nested[0]) if nested else None
