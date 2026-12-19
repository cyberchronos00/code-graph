"""`cg rules`: write a short, idempotent "use cg first" snippet into agent guidance files.

The block sits between `<!-- code-graph:start -->` and `<!-- code-graph:end -->`. A re-run
replaces only that block. Bytes outside it stay. Default target is `AGENTS.md`.
`--target claude` writes `CLAUDE.md`; `--target cursor` writes `.cursor/rules/code-graph.mdc`.
This command does not install git hooks.
"""
from __future__ import annotations

import re
from pathlib import Path

START = "<!-- code-graph:start -->"
END = "<!-- code-graph:end -->"
TARGETS = {"agents": "AGENTS.md", "claude": "CLAUDE.md", "cursor": ".cursor/rules/code-graph.mdc"}
MDC_HEADER = (
    "---\n"
    "description: Start unfamiliar tasks with cg brief; run cg check before opening a PR\n"
    "alwaysApply: true\n"
    "---\n"
)
_SECTION = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)

# Body is 6 lines so the managed snippet stays in the 5–8 line range.
SNIPPET = """\
# Code graph (cg)
Start unfamiliar tasks with `cg brief` (or MCP `brief`) before grepping or reading whole files.
Read one symbol with `cg snippet` (or MCP `snippet`) instead of opening a whole file.
See which tests and entry points a change reaches with `cg affected` (or MCP `affected`).
Before opening a PR, run `cg check` (or MCP `check`).
Without MCP, pass `--db out/graph.db` to those commands.
"""


def section() -> str:
    return f"{START}\n{SNIPPET}{END}"


def _with_section(old: str, sec: str) -> str:
    if _SECTION.search(old):
        return _SECTION.sub(lambda _m: sec, old, count=1)
    if not old:
        return sec + "\n"
    return old + ("" if old.endswith("\n\n") else "\n" if old.endswith("\n") else "\n\n") + sec + "\n"


def plan_file(path: Path, cursor: bool = False) -> dict:
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    new = _with_section(old, section())
    if cursor and not new.startswith("---\n"):
        new = MDC_HEADER + new
    if new == old:
        return {"path": str(path), "action": "noop", "old": old, "new": old}
    action = "insert" if not _SECTION.search(old) else "update"
    return {"path": str(path), "action": action, "old": old, "new": new}


def selected(root: Path, targets: list[str] | None, all_targets: bool) -> list[str]:
    if all_targets:
        return list(TARGETS)
    if targets:
        return [t for t in TARGETS if t in targets]
    return ["agents"]


def run(root: str = ".", targets: list[str] | None = None, all_targets: bool = False,
        dry_run: bool = False, out=print) -> int:
    rootp = Path(root)
    sel = selected(rootp, targets, all_targets)
    if not sel:
        out("cg rules: pass --target agents|claude|cursor (repeatable), or --all")
        return 2
    plans = [plan_file(rootp / TARGETS[t], cursor=(t == "cursor")) for t in sel]
    changing = [p for p in plans if p["action"] != "noop"]
    for p in plans:
        rel = p["path"]
        if p["action"] == "noop":
            out(f"{rel}: no change (snippet up to date)")
        else:
            out(f"{rel}: {p['action']}")
    if dry_run:
        out("(dry run: nothing written)")
        return 0
    if not changing:
        out("nothing to do")
        return 0
    for p in changing:
        fp = Path(p["path"])
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(p["new"], encoding="utf-8")
        out(f"wrote {p['path']} ({p['action']})")
    return 0
