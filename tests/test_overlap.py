"""`cg overlap` / MCP `overlap`: symbol-level branch overlap on temp git repos."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.overlap import format_result, overlap

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

ROOT = Path(__file__).resolve().parents[1]
G = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

FILES = {
    "pyproject.toml": '[project]\nname = "ov"\nversion = "0"\n',
    "app/__init__.py": "",
    "app/util.py": (
        "def add(a, b):\n"
        "    return a + b\n"
        "\n"
        "\n"
        "def orphan():\n"
        "    return 7\n"
    ),
    "app/svc.py": (
        "from app.util import add\n"
        "\n"
        "\n"
        "def total():\n"
        "    return add(1, 2)\n"
    ),
    "app/other.py": (
        "def ping():\n"
        "    return 'pong'\n"
    ),
}


def _git(repo: Path, *args):
    return subprocess.run(["git", "-C", str(repo), *G, *args], check=True, capture_output=True, text=True)


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def _cli(cwd, db, *args):
    return subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", *map(str, args), "--db", str(db)],
        cwd=cwd, capture_output=True, text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT)},
    )


def _init(tmp: Path) -> tuple[Path, Path]:
    repo = _write(tmp / "ov", FILES)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    db = tmp / "g.db"
    index_project(repo, db, "ov")
    return repo, db


def _branch(repo: Path, name: str, edits: dict[str, tuple[str, str]]):
    _git(repo, "checkout", "-qb", name, "main")
    for rel, (old, new) in edits.items():
        p = repo / rel
        text = p.read_text(encoding="utf-8")
        assert old in text, (rel, old, text)
        p.write_text(text.replace(old, new, 1), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", name)
    _git(repo, "checkout", "-q", "main")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    return _init(tmp_path)


def test_direct_symbol_overlap(repo):
    r, db = repo
    _branch(r, "feat-a", {"app/util.py": ("return a + b", "return a + b + 0")})
    _branch(r, "feat-b", {"app/util.py": ("return a + b", "return a + b + 1")})
    st = GraphStore(str(db))
    res = overlap(st, root=str(r), branches=["feat-a", "feat-b"], base="main")
    names = {row["name"] for row in res["direct"]}
    assert "add" in names
    assert res["counts"]["direct"] >= 1
    assert any(p["retest"] and p["kind"] == "direct" for p in res["pairs"])
    text = format_result(res, "text")
    assert "# overlap" in text and "direct" in text and "add" in text
    payload = json.loads(format_result(res, "json"))
    assert payload["base"] == "main"
    assert payload["direct"]


def test_one_hop_caller_callee(repo):
    r, db = repo
    _branch(r, "feat-lib", {"app/util.py": ("return a + b", "return a + b + 0")})
    _branch(r, "feat-app", {"app/svc.py": ("return add(1, 2)", "return add(2, 3)")})
    st = GraphStore(str(db))
    res = overlap(st, root=str(r), branches=["feat-lib", "feat-app"], base="main")
    assert res["counts"]["direct"] == 0
    assert res["counts"]["one_hop"] >= 1
    kinds = {row["kind"] for row in res["one_hop"]}
    assert "caller_callee" in kinds or "contract" in kinds
    names = {(row["left"]["name"], row["right"]["name"]) for row in res["one_hop"]}
    flat = {n for pair in names for n in pair}
    assert "add" in flat and "total" in flat
    assert res["retest_together"]
    # foundational callee branch merges first
    assert res["merge_order"].index("feat-lib") < res["merge_order"].index("feat-app")


def test_benign_same_file_unrelated_symbols(repo):
    r, db = repo
    _branch(r, "feat-add", {"app/util.py": ("return a + b", "return a + b + 0")})
    _branch(r, "feat-orphan", {"app/util.py": ("return 7", "return 8")})
    st = GraphStore(str(db))
    res = overlap(st, root=str(r), branches=["feat-add", "feat-orphan"], base="main")
    assert res["counts"]["direct"] == 0
    assert res["counts"]["one_hop"] == 0
    assert res["counts"]["same_file"] >= 1
    files = {row["file"] for row in res["same_file"]}
    assert "app/util.py" in files
    text = format_result(res, "text")
    assert "same-file (benign)" in text
    assert "app/util.py" in text
    # benign pairs are not flagged to retest
    assert not res["retest_together"]


def test_all_and_pattern(repo):
    r, db = repo
    _branch(r, "feat-a", {"app/util.py": ("return a + b", "return a + b + 0")})
    _branch(r, "feat-b", {"app/svc.py": ("return add(1, 2)", "return add(2, 3)")})
    _branch(r, "wip-x", {"app/other.py": ("return 'pong'", "return 'ping'")})
    st = GraphStore(str(db))
    all_res = overlap(st, root=str(r), all_branches=True, base="main")
    names = {b["name"] for b in all_res["branches"]}
    assert names == {"feat-a", "feat-b", "wip-x"}
    filtered = overlap(st, root=str(r), all_branches=True, pattern="feat*", base="main")
    assert {b["name"] for b in filtered["branches"]} == {"feat-a", "feat-b"}
    with pytest.raises(ValueError, match="at least two"):
        overlap(st, root=str(r), pattern="wip", all_branches=True, base="main")
    feat = overlap(st, root=str(r), pattern="feat", base="main")
    assert {b["name"] for b in feat["branches"]} == {"feat-a", "feat-b"}


def test_merge_order_non_overlapping_first(repo):
    r, db = repo
    _branch(r, "feat-lib", {"app/util.py": ("return a + b", "return a + b + 0")})
    _branch(r, "feat-app", {"app/svc.py": ("return add(1, 2)", "return add(2, 3)")})
    _branch(r, "feat-other", {"app/other.py": ("return 'pong'", "return 'ping'")})
    st = GraphStore(str(db))
    res = overlap(st, root=str(r), branches=["feat-app", "feat-lib", "feat-other"], base="main")
    order = res["merge_order"]
    assert order[0] == "feat-other"
    assert order.index("feat-lib") < order.index("feat-app")
    pairs = {tuple(row["branches"]) for row in res["retest_together"]}
    assert ("feat-app", "feat-lib") in pairs or ("feat-lib", "feat-app") in pairs
    assert not any("feat-other" in row["branches"] for row in res["retest_together"])


def test_cli_text_json_and_errors(repo, tmp_path):
    r, db = repo
    _branch(r, "feat-a", {"app/util.py": ("return a + b", "return a + b + 0")})
    _branch(r, "feat-b", {"app/util.py": ("return a + b", "return a + b + 1")})
    text = _cli(r, db, "overlap", "feat-a", "feat-b", "--base", "main")
    assert text.returncode == 0, text.stderr
    assert "# overlap" in text.stdout and "add" in text.stdout
    js = _cli(r, db, "overlap", "feat-a", "feat-b", "--base", "main", "--format", "json")
    assert js.returncode == 0, js.stderr
    payload = json.loads(js.stdout)
    assert payload["counts"]["direct"] >= 1
    allp = _cli(r, db, "overlap", "--all", "--pattern", "feat*", "--base", "main")
    assert allp.returncode == 0, allp.stderr
    missing = _cli(r, db, "overlap")
    assert missing.returncode == 2
    bad = _cli(r, db, "overlap", "feat-a", "no-such-branch", "--base", "main")
    assert bad.returncode == 2
    nodb = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "overlap", "feat-a", "feat-b",
         "--db", str(tmp_path / "nope.db")],
        cwd=r, capture_output=True, text=True)
    assert nodb.returncode == 2


def test_mcp_overlap(repo):
    r, db = repo
    _branch(r, "feat-a", {"app/util.py": ("return a + b", "return a + b + 0")})
    _branch(r, "feat-b", {"app/svc.py": ("return add(1, 2)", "return add(2, 3)")})
    from cg_code_graph import mcp_server as M
    old = dict(M.STATE)
    M.STATE.update(db=str(db), root=str(r))
    try:
        import asyncio
        res = asyncio.run(M.server.call_tool(
            "overlap", {"branches": ["feat-a", "feat-b"], "base": "main"}))
        txt = res.content[0].text
        assert "# overlap" in txt
        assert "1-hop" in txt or "direct" in txt
        packed = asyncio.run(M.server.call_tool(
            "overlap", {"all": True, "pattern": "feat*", "base": "main", "format": "json"}))
        payload = json.loads(packed.content[0].text)
        assert {b["name"] for b in payload["branches"]} == {"feat-a", "feat-b"}
        tools = asyncio.run(M.server.list_tools())
        names = {t.name for t in tools}
        assert "overlap" in names
        desc = next(t.description for t in tools if t.name == "overlap")
        assert desc.startswith("Use ")
        bad = asyncio.run(M.server.call_tool("overlap", {}))
        assert "pass branches" in bad.content[0].text
    finally:
        M.STATE.clear()
        M.STATE.update(old)


def test_default_base_is_main(repo):
    r, db = repo
    _branch(r, "feat-a", {"app/other.py": ("return 'pong'", "return 'ping'")})
    _branch(r, "feat-b", {"app/util.py": ("return 7", "return 8")})
    st = GraphStore(str(db))
    res = overlap(st, root=str(r), branches=["feat-a", "feat-b"])
    assert res["base"] == "main"
