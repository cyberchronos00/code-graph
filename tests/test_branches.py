"""`cg branches` / MCP `branches`: enum and union switch / when / match sites."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.branches import (
    analyze_type, branches, diff_findings, extract_sites, extract_types, scan,
)
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]

TS = {
    "package.json": '{"name": "br-ts"}\n',
    "src/status.ts": """export enum Status { Open, Closed, Pending }
export function handle(s: Status): number {
  switch (s) {
    case Status.Open: return 1;
    case Status.Closed: return 2;
    default: return 0;
  }
}
export function exhaustive(s: Status): number {
  switch (s) {
    case Status.Open: return 1;
    case Status.Closed: return 2;
    case Status.Pending: return 3;
  }
}
export type Kind = "click" | "hover" | "focus";
export function onKind(k: Kind): number {
  switch (k) {
    case "click": return 1;
    case "hover": return 2;
    default: return 0;
  }
}
export type Event =
  | { kind: "click"; x: number }
  | { kind: "hover"; y: number }
  | { kind: "focus" };
export function onEvent(e: Event): number {
  switch (e.kind) {
    case "click": return 1;
    case "hover": return 2;
    default: return 0;
  }
}
""",
}

PY = {
    "pyproject.toml": '[project]\nname = "br-py"\nversion = "0"\n',
    "app/__init__.py": "",
    "app/status.py": '''from enum import Enum

class Status(Enum):
    OPEN = "open"
    CLOSED = "closed"
    PENDING = "pending"

def handle(s):
    match s:
        case Status.OPEN:
            return 1
        case Status.CLOSED:
            return 2
        case _:
            return 0

def exhaustive(s):
    match s:
        case Status.OPEN:
            return 1
        case Status.CLOSED:
            return 2
        case Status.PENDING:
            return 3

def chain(s):
    if s == Status.OPEN:
        return 1
    elif s == Status.CLOSED:
        return 2
    else:
        return 0
''',
}

SWIFT = {
    "Package.swift": "// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: \"br\")\n",
    "Sources/Status.swift": """enum Status { case open, closed, pending }
func handle(_ s: Status) {
  switch s {
  case .open: break
  case .closed: break
  default: break
  }
}
func exhaustive(_ s: Status) {
  switch s {
  case .open: break
  case .closed: break
  case .pending: break
  }
}
""",
}

KOTLIN = {
    "src/Status.kt": """enum class Status { OPEN, CLOSED, PENDING }
fun handle(s: Status): Int {
  return when (s) {
    Status.OPEN -> 1
    Status.CLOSED -> 2
    else -> 0
  }
}
fun exhaustive(s: Status): Int {
  return when (s) {
    Status.OPEN -> 1
    Status.CLOSED -> 2
    Status.PENDING -> 3
  }
}
sealed class Outcome
data class Ok(val v: Int) : Outcome()
data class Err(val m: String) : Outcome()
fun show(r: Outcome): Int {
  return when (r) {
    is Ok -> 1
    else -> 0
  }
}
""",
}

DART = {
    "lib/status.dart": """enum Status { open, closed, pending }
int handle(Status s) {
  switch (s) {
    case Status.open: return 1;
    case Status.closed: return 2;
    default: return 0;
  }
}
int exhaustive(Status s) {
  switch (s) {
    case Status.open: return 1;
    case Status.closed: return 2;
    case Status.pending: return 3;
  }
}
""",
}

RUST = {
    "src/status.rs": """enum Status { Open, Closed, Pending }
fn handle(s: Status) -> i32 {
  match s {
    Status::Open => 1,
    Status::Closed => 2,
    _ => 0,
  }
}
fn exhaustive(s: Status) -> i32 {
  match s {
    Status::Open => 1,
    Status::Closed => 2,
    Status::Pending => 3,
  }
}
""",
}

GO = {
    "status.go": """package status
type Status int
const (
  Open Status = iota
  Closed
  Pending
)
func handle(s Status) int {
  switch s {
  case Open:
    return 1
  case Closed:
    return 2
  default:
    return 0
  }
}
func exhaustive(s Status) int {
  switch s {
  case Open:
    return 1
  case Closed:
    return 2
  case Pending:
    return 3
  }
  return -1
}
""",
}

PHP = {
    "src/Status.php": """<?php
enum Status { case Open; case Closed; case Pending; }
function handle(Status $s): int {
  return match ($s) {
    Status::Open => 1,
    Status::Closed => 2,
    default => 0,
  };
}
function exhaustive(Status $s): int {
  return match ($s) {
    Status::Open => 1,
    Status::Closed => 2,
    Status::Pending => 3,
  };
}
""",
}


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def _index(tmp: Path, files: dict, name: str):
    repo = _write(tmp / name, files)
    db = tmp / f"{name}.db"
    index_project(repo, db, name)
    return repo, db


def _cli(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=cwd, capture_output=True, text=True, env=e)


def _sites_for(files: dict, spec: str):
    types, sites = scan(files)
    hits = [t for t in types if t.name == spec]
    assert hits, (spec, [t.name for t in types])
    return analyze_type(hits[0], sites)


def _assert_catch_and_exhaustive(report, missing_case: str):
    catch = [s for s in report["sites"] if s["has_catch_all"]]
    full = [s for s in report["sites"] if not s["has_catch_all"] and not s["missing_cases"]]
    assert catch, report
    assert any(missing_case in s["missing_cases"] for s in catch), catch
    assert full, report


def test_extract_typescript_enum_union_and_discriminant():
    r = _sites_for({"src/status.ts": TS["src/status.ts"]}, "Status")
    _assert_catch_and_exhaustive(r, "Pending")
    kind = _sites_for({"src/status.ts": TS["src/status.ts"]}, "Kind")
    assert kind["sites"] and kind["sites"][0]["has_catch_all"]
    assert "focus" in kind["sites"][0]["missing_cases"]
    ev = _sites_for({"src/status.ts": TS["src/status.ts"]}, "Event")
    assert ev["discriminant"] == "kind"
    assert ev["sites"] and "focus" in ev["sites"][0]["missing_cases"]


def test_extract_python_match_and_elif():
    r = _sites_for({"app/status.py": PY["app/status.py"]}, "Status")
    forms = {s["form"] for s in r["sites"]}
    assert "match" in forms and "if_chain" in forms
    _assert_catch_and_exhaustive(r, "PENDING")


@pytest.mark.parametrize("files,path,spec,missing", [
    (SWIFT, "Sources/Status.swift", "Status", "pending"),
    (KOTLIN, "src/Status.kt", "Status", "PENDING"),
    (DART, "lib/status.dart", "Status", "pending"),
    (RUST, "src/status.rs", "Status", "Pending"),
    (GO, "status.go", "Status", "Pending"),
    (PHP, "src/Status.php", "Status", "Pending"),
])
def test_extract_major_languages(files, path, spec, missing):
    r = _sites_for({path: files[path]}, spec)
    _assert_catch_and_exhaustive(r, missing)


def test_kotlin_sealed_when():
    r = _sites_for({"src/Status.kt": KOTLIN["src/Status.kt"]}, "Outcome")
    assert r["kind"] == "sealed"
    assert r["sites"]
    assert r["sites"][0]["has_catch_all"]
    assert "Err" in r["sites"][0]["missing_cases"]


def test_cli_branches_text_json_and_catch_all_only(tmp_path):
    repo, db = _index(tmp_path, PY, "brpy")
    text = _cli(repo, "branches", "Status", "--db", db)
    assert text.returncode == 0, text.stderr + text.stdout
    assert "Status" in text.stdout and "catch-all: yes" in text.stdout
    js = _cli(repo, "branches", "Status", "--db", db, "--format", "json")
    data = json.loads(js.stdout)
    assert data["status"] == "ok"
    assert data["types"][0]["cases"] == ["OPEN", "CLOSED", "PENDING"]
    only = json.loads(_cli(repo, "branches", "Status", "--db", db, "--format", "json",
                           "--catch-all-only").stdout)
    assert only["sites"]
    assert all(s["has_catch_all"] for s in only["sites"])
    miss = _cli(repo, "branches", "NoSuchEnum", "--db", db)
    assert miss.returncode == 1


def test_cli_help_lists_branches():
    p = _cli(ROOT, "branches", "-h")
    assert p.returncode == 0
    assert "--catch-all-only" in p.stdout and "--auto-refresh" in p.stdout


def test_mcp_branches(tmp_path):
    repo, db = _index(tmp_path, TS, "brts")
    from cg_code_graph import mcp_server as M
    M.configure(single_db=str(db))
    M.STATE["root"] = str(repo)
    try:
        text = M.branches(symbol="Status")
        assert "Status" in text and "catch-all" in text
        data = json.loads(M.branches(symbol="Status", format="json"))
        assert data["status"] == "ok" and data["sites"]
        only = json.loads(M.branches(symbol="Kind", catch_all_only=True, format="json"))
        assert only["sites"] and all(s["has_catch_all"] for s in only["sites"])
    finally:
        import importlib
        importlib.reload(M)


@pytest.mark.skipif(not shutil.which("git"), reason="git not installed")
def test_check_diff_flags_new_case_hitting_catch_all(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        **PY,
        ".gitignore": "out/\n",
        "app/status.py": '''from enum import Enum

class Status(Enum):
    OPEN = "open"
    CLOSED = "closed"

def handle(s):
    match s:
        case Status.OPEN:
            return 1
        case Status.CLOSED:
            return 2
        case _:
            return 0
''',
    }
    repo = _write(tmp_path / "gate", files)
    g = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "-C", str(repo), *g, "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), *g, "commit", "-qm", "A"], check=True, capture_output=True)
    (repo / "out").mkdir()
    index_project(repo, repo / "out/graph.db", "gate")
    src = (repo / "app/status.py").read_text(encoding="utf-8")
    (repo / "app/status.py").write_text(
        src.replace('CLOSED = "closed"\n', 'CLOSED = "closed"\n    PENDING = "pending"\n'),
        encoding="utf-8")
    p = _cli(repo, "check", "--diff", "--fail-on", "warning", "--format", "json")
    data = json.loads(p.stdout)
    rules = {f["rule"] for f in data["findings"]}
    assert "enum_catch_all" in rules, data["findings"]
    hit = next(f for f in data["findings"] if f["rule"] == "enum_catch_all")
    assert "PENDING" in hit["message"]
    assert hit.get("has_catch_all") is True
    assert p.returncode == 1


def test_diff_findings_new_case_without_reindex():
    base = {"app/status.py": PY["app/status.py"].replace('    PENDING = "pending"\n', "")}
    head = {"app/status.py": PY["app/status.py"]}
    rows = diff_findings(".", base, head, head)
    assert rows
    assert any(r["case"] == "PENDING" and r["has_catch_all"] for r in rows)


def test_branches_query_helper(tmp_path):
    repo, db = _index(tmp_path, PY, "brq")
    from cg_code_graph.core.store import GraphStore
    st = GraphStore(db)
    try:
        res = branches(st, "Status", root=str(repo))
        assert res["status"] == "ok"
        assert res["types"][0]["catch_all_count"] >= 1
    finally:
        st.db.close()
