"""`cg pack` / MCP `pack`: token-budgeted context, ranking, truncation, coverage confidence."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.pack import (
    DEFAULT_BUDGET, confidence_summary, estimate_tokens, format_result, pack,
)

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

PY_FILES = {
    "pyproject.toml": '[project]\nname = "pk"\nversion = "0"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    "app/__init__.py": "",
    "app/util.py": (
        "def helper():\n    return 1\n\n\n"
        "def target():\n    return helper() + 1\n\n\n"
        "def other():\n    return helper()\n"
    ),
    "app/svc.py": "from app.util import target\n\ndef use_target():\n    return target()\n",
    "tests/test_svc.py": (
        "from app.svc import use_target\n\n"
        "def test_use_target():\n    assert use_target() == 2\n"
    ),
}


def _git(repo, *args):
    cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=True)


def _cli(repo, db, *args):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *args, "--db", str(db)],
                          cwd=repo, capture_output=True, text=True)


def _write(repo: Path, files: dict):
    for rel, body in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


def _init_repo(repo: Path, files: dict):
    _write(repo, files)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True, text=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")


@pytest.fixture(scope="module")
def pyfix(tmp_path_factory):
    repo = tmp_path_factory.mktemp("pk")
    db = tmp_path_factory.mktemp("pkdb") / "g.db"
    _init_repo(repo, PY_FILES)
    index_project(repo, db, "pk")
    return repo, db


def test_estimate_tokens_is_deterministic():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    assert estimate_tokens("hello world") == estimate_tokens("hello world")


def test_target_pack_includes_definition_neighbors_and_tests(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    res = pack(st, target="app.util.target", budget=4000, root=str(repo))
    assert res["mode"] == "target"
    assert res["tokens_used"] <= res["budget"] == 4000
    assert res["seeds"] and res["seeds"][0]["name"] == "target"
    md = res["markdown"]
    assert "target" in md
    assert "use_target" in md or "caller" in md
    assert "helper" in md
    assert "PaymentsClient" not in md
    assert "test_use_target" in md
    assert "confidence:" in md
    assert res["confidence"]["extraction"] in ("exact", "heuristic", "mixed", "unknown")
    assert res["confidence"]["freshness"] in ("fresh", "stale", "unknown")
    assert "python" in (res["confidence"].get("languages") or {})


def test_budget_is_strict_and_priority_keeps_target(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    small = pack(st, target="app.util.target", budget=80, root=str(repo))
    assert small["tokens_used"] <= small["budget"]
    assert estimate_tokens(small["markdown"]) <= small["budget"]
    assert small["truncated"] is True
    # target definition survives a tight budget; lower-priority sections are omitted or truncated
    assert any(s["section"] == "target" for s in small["sections"])
    large = pack(st, target="app.util.target", budget=4000, root=str(repo))
    assert large["tokens_used"] <= 4000
    # deterministic: two runs produce the same markdown
    again = pack(st, target="app.util.target", budget=80, root=str(repo))
    assert again["markdown"] == small["markdown"]
    assert again["omitted"] == small["omitted"]


def test_file_mode(pyfix):
    repo, db = pyfix
    res = pack(GraphStore(str(db)), files=["app/util.py"], budget=4000, root=str(repo))
    assert res["mode"] == "file"
    names = {s["name"] for s in res["seeds"]}
    assert {"helper", "target", "other"} <= names
    assert res["tokens_used"] <= 4000


def test_diff_mode(pyfix):
    repo, db = pyfix
    path = repo / "app" / "util.py"
    original = path.read_text()
    path.write_text(original.replace("return helper() + 1", "return helper() + 2"))
    try:
        res = pack(GraphStore(str(db)), diff="", budget=4000, root=str(repo))
        assert res["mode"] == "diff"
        names = {s["name"] for s in res["seeds"]}
        assert "target" in names
        assert res["tokens_used"] <= 4000
        sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
        res2 = pack(GraphStore(str(db)), since=sha, budget=4000, root=str(repo))
        assert "target" in {s["name"] for s in res2["seeds"]}
    finally:
        path.write_text(original)


def test_cli_markdown_json_and_bundle_still_works(pyfix, tmp_path):
    repo, db = pyfix
    proc = _cli(repo, db, "pack", "app.util.target", "--budget", "4000")
    assert proc.returncode == 0, proc.stderr
    assert "# pack" in proc.stdout
    assert "confidence:" in proc.stdout
    assert estimate_tokens(proc.stdout.rstrip("\n")) <= 4000 or estimate_tokens(proc.stdout) <= 4000
    js = _cli(repo, db, "pack", "app.util.target", "--format", "json", "--budget", "500")
    assert js.returncode == 0, js.stderr
    payload = json.loads(js.stdout)
    assert payload["budget"] == 500
    assert payload["tokens_used"] <= 500
    assert "confidence" in payload
    miss = _cli(repo, db, "pack", "--budget", "100")
    assert miss.returncode == 2
    # existing bundle form is unchanged
    bundle = tmp_path / "code-graph.tar.gz"
    bundled = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "pack", "--db", str(db), "-o", str(bundle), "--json"],
        cwd=repo, capture_output=True, text=True)
    assert bundled.returncode == 0, bundled.stderr
    assert json.loads(bundled.stdout)["nodes"] > 0


def test_cli_file_and_search_json_confidence(pyfix):
    repo, db = pyfix
    proc = _cli(repo, db, "pack", "--file", "app/svc.py", "--format", "json")
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["mode"] == "file"
    search = _cli(repo, db, "search", "target", "--json")
    assert search.returncode == 0, search.stderr
    s = json.loads(search.stdout)
    assert "confidence" in s and "extraction" in s["confidence"]
    impact = _cli(repo, db, "impact", "app.util.target", "--json")
    assert impact.returncode == 0, impact.stderr
    imp = json.loads(impact.stdout)
    assert "confidence" in imp and "freshness" in imp["confidence"]


def test_confidence_summary_reports_language_mode(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    ids = [n["id"] for n in st.q("SELECT id FROM nodes WHERE name='target'")]
    conf = confidence_summary(st, ids, db=str(db), root=str(repo))
    assert conf["languages"].get("python") in ("exact", "heuristic")
    assert conf["extraction"] in ("exact", "heuristic", "mixed")


def test_mcp_pack_and_query_confidence(pyfix):
    repo, db = pyfix
    from cg_code_graph import mcp_server as M
    old = dict(M.STATE)
    M.STATE.update(db=str(db), root=str(repo))
    try:
        import asyncio
        res = asyncio.run(M.server.call_tool("pack", {"target": "app.util.target", "budget": 4000}))
        txt = res.content[0].text
        assert "# pack" in txt and "confidence:" in txt
        assert estimate_tokens(txt) <= 4000
        sc = res.structured_content or {}
        assert "confidence" in sc
        packed = asyncio.run(M.server.call_tool("pack", {"target": "app.util.target", "budget": 120, "format": "json"}))
        payload = json.loads(packed.content[0].text)
        assert payload["tokens_used"] <= 120
        search = asyncio.run(M.server.call_tool("search", {"name": "target"}))
        assert "confidence" in (search.structured_content or {})
        impact = asyncio.run(M.server.call_tool("impact", {"method": "app.util.target"}))
        assert "confidence" in (impact.structured_content or {})
        callers = asyncio.run(M.server.call_tool("callers", {"symbol": "app.util.target"}))
        assert "confidence" in (callers.structured_content or {})
        missing = asyncio.run(M.server.call_tool("pack", {}))
        assert "pass target" in missing.content[0].text
    finally:
        M.STATE.clear()
        M.STATE.update(old)


def test_default_budget_constant():
    assert DEFAULT_BUDGET == 4000
    assert format_result({"markdown": "hi", "budget": 10}, "markdown") == "hi"
