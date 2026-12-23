"""`cg onboard` / MCP `onboard`: compact orientation, token cap, determinism, formats."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.onboard import DEFAULT_BUDGET, clamp_budget, format_result, onboard
from cg_code_graph.pack import estimate_tokens

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

PY_FILES = {
    "pyproject.toml": '[project]\nname = "ob"\nversion = "0"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    "app/__init__.py": "",
    "app/util.py": (
        "def helper():\n    return 1\n\n\n"
        "def target():\n    return helper() + 1\n"
    ),
    "app/svc.py": "from app.util import helper, target\n\ndef use():\n    return helper() + target()\n",
    "app/api.py": (
        "from app.svc import use\n\n"
        "def health():\n    return use()\n"
    ),
    "lib/shared.py": "from app.util import helper\n\ndef wrap():\n    return helper()\n",
    "tests/test_svc.py": (
        "from app.svc import use\n\n"
        "def test_use():\n    assert use() == 3\n"
    ),
}

POLY_FILES = {
    **PY_FILES,
    "go.mod": "module example.com/ob\n\ngo 1.22\n",
    "worker/main.go": (
        "package main\n\n"
        "func Helper() int { return 1 }\n\n"
        "func main() { _ = Helper() }\n"
    ),
    "worker/main_test.go": (
        "package main\n\n"
        "import \"testing\"\n\n"
        "func TestHelper(t *testing.T) {\n"
        "    if Helper() != 1 { t.Fatal(\"helper\") }\n"
        "}\n"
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
    repo = tmp_path_factory.mktemp("ob")
    db = tmp_path_factory.mktemp("obdb") / "g.db"
    _init_repo(repo, PY_FILES)
    index_project(repo, db, "ob")
    return repo, db


@pytest.fixture(scope="module")
def polyfix(tmp_path_factory):
    repo = tmp_path_factory.mktemp("obp")
    db = tmp_path_factory.mktemp("obpdb") / "g.db"
    _init_repo(repo, POLY_FILES)
    index_project(repo, db, "obp")
    return repo, db


def test_default_budget_and_clamp():
    assert DEFAULT_BUDGET == 1200
    assert clamp_budget(1200) == 1200
    assert clamp_budget(1) >= 1
    with pytest.raises(ValueError):
        clamp_budget(0)


def test_single_language_sections_and_runner(pyfix):
    repo, db = pyfix
    res = onboard(GraphStore(str(db)), budget=1200, root=str(repo), db=str(db))
    md = res["markdown"]
    assert md.startswith("# onboard")
    assert "## modules" in md and "## surface" in md and "## hubs" in md and "## tests" in md
    assert "python" in md
    assert "freshness=" in md
    assert "pytest" in md
    names = {m["name"] for m in res["modules"]}
    assert "app" in names
    assert res["tokens_used"] <= res["budget"] == 1200
    assert estimate_tokens(md) <= 1200
    assert res["stack"]["languages"]
    assert "python" in res["stack"]["languages"]
    assert res["tests"]["runners"]
    assert any(r["runner"] == "pytest" for r in res["tests"]["runners"])
    assert res["hubs"]["files"] or res["hubs"]["symbols"]


def test_polyglot_detects_python_and_go(polyfix):
    repo, db = polyfix
    res = onboard(GraphStore(str(db)), budget=1200, root=str(repo), db=str(db))
    langs = set(res["stack"]["languages"])
    md = res["markdown"]
    assert "python" in langs or "python" in md
    # Go may be listed from detection even on the heuristic layer.
    assert "go" in langs or "go" in md or "worker" in md
    runners = {r["ecosystem"] for r in res["tests"]["runners"]}
    assert "python" in runners
    assert "go" in runners or "go test" in md
    names = {m["name"] for m in res["modules"]}
    assert "app" in names
    assert "worker" in names or "go" in md


def test_determinism(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    a = onboard(st, budget=800, root=str(repo), db=str(db))
    b = onboard(st, budget=800, root=str(repo), db=str(db))
    assert a["markdown"] == b["markdown"]
    assert a["modules"] == b["modules"]
    assert a["omitted"] == b["omitted"]
    ja = format_result(onboard(st, budget=800, root=str(repo), db=str(db), fmt="json"), "json")
    jb = format_result(onboard(st, budget=800, root=str(repo), db=str(db), fmt="json"), "json")
    assert ja == jb


def test_token_cap_is_strict(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    for budget in (1200, 400, 120, 48):
        res = onboard(st, budget=budget, root=str(repo), db=str(db))
        assert res["budget"] == budget
        assert res["tokens_used"] <= budget
        assert estimate_tokens(res["markdown"]) <= budget
        js = onboard(st, budget=budget, root=str(repo), db=str(db), fmt="json")
        text = format_result(js, "json")
        assert estimate_tokens(text) <= budget
        json.loads(text)


def test_cli_markdown_json_output(pyfix, tmp_path):
    repo, db = pyfix
    proc = _cli(repo, db, "onboard", "--budget", "1200")
    assert proc.returncode == 0, proc.stderr
    assert "# onboard" in proc.stdout
    assert "## modules" in proc.stdout
    assert estimate_tokens(proc.stdout.rstrip("\n")) <= 1200 or estimate_tokens(proc.stdout) <= 1200
    js = _cli(repo, db, "onboard", "--format", "json", "--budget", "800")
    assert js.returncode == 0, js.stderr
    payload = json.loads(js.stdout)
    assert payload["budget"] == 800
    assert payload["tokens_used"] <= 800
    assert "stack" in payload and "modules" in payload
    out = tmp_path / "orient.md"
    written = _cli(repo, db, "onboard", "--output", str(out), "--budget", "600")
    assert written.returncode == 0, written.stderr
    assert out.is_file()
    body = out.read_text()
    assert "# onboard" in body
    assert estimate_tokens(body.rstrip("\n")) <= 600 or estimate_tokens(body) <= 600
    missing = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "onboard", "--db", str(tmp_path / "nope.db")],
        cwd=repo, capture_output=True, text=True)
    assert missing.returncode == 2


def test_mcp_onboard(pyfix):
    repo, db = pyfix
    from cg_code_graph import mcp_server as M
    old = dict(M.STATE)
    M.STATE.update(db=str(db), root=str(repo))
    try:
        import asyncio
        res = asyncio.run(M.server.call_tool("onboard", {"budget": 1200}))
        txt = res.content[0].text
        assert "# onboard" in txt
        assert "## modules" in txt
        assert estimate_tokens(txt) <= 1200
        packed = asyncio.run(M.server.call_tool("onboard", {"budget": 200, "format": "json"}))
        payload = json.loads(packed.content[0].text)
        assert payload["tokens_used"] <= 200
        assert "stack" in payload
        tools = asyncio.run(M.server.list_tools())
        names = {t.name for t in tools}
        assert "onboard" in names
    finally:
        M.STATE.clear()
        M.STATE.update(old)
