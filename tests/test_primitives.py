"""`cg primitives` / MCP `primitives`: fan-in ranking, scoping, pack hints, MCP."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.model import Edge, Node
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.pack import estimate_tokens, pack
from cg_code_graph.primitives import discover, for_area, format_result, infer_categories

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

PY_FILES = {
    "pyproject.toml": '[project]\nname = "pr"\nversion = "0"\n',
    "lib/__init__.py": "",
    "lib/http.py": (
        "import requests\n\n"
        "def fetch_json(url):\n"
        "    return requests.get(url).json()\n"
    ),
    "lib/format.py": (
        "def format_money(amount):\n"
        "    return f'{amount:.2f}'\n"
    ),
    "lib/auth.py": (
        "def require_user(token):\n"
        "    if not token:\n"
        "        raise PermissionError('auth')\n"
        "    return token\n"
    ),
    "lib/db.py": (
        "def query_users(conn):\n"
        "    return conn.execute('select 1').fetchall()\n"
    ),
    "lib/util.py": (
        "def clamp(n, lo, hi):\n"
        "    return max(lo, min(hi, n))\n\n\n"
        "def once_used():\n"
        "    return 1\n"
    ),
    "app/__init__.py": "",
    "app/api.py": (
        "from lib.http import fetch_json\n"
        "from lib.auth import require_user\n"
        "from lib.format import format_money\n"
        "from lib.util import clamp\n\n"
        "def list_items(token):\n"
        "    require_user(token)\n"
        "    clamp(1, 0, 2)\n"
        "    return format_money(len(fetch_json('/items')))\n"
    ),
    "app/web.py": (
        "from lib.http import fetch_json\n"
        "from lib.format import format_money\n"
        "from lib.util import clamp\n"
        "from lib.db import query_users\n\n"
        "def page(conn):\n"
        "    clamp(2, 0, 3)\n"
        "    query_users(conn)\n"
        "    return format_money(len(fetch_json('/page')))\n"
    ),
    "jobs/__init__.py": "",
    "jobs/worker.py": (
        "from lib.http import fetch_json\n"
        "from lib.auth import require_user\n"
        "from lib.db import query_users\n"
        "from lib.util import clamp, once_used\n\n"
        "def run(conn, token):\n"
        "    require_user(token)\n"
        "    clamp(3, 0, 4)\n"
        "    once_used()\n"
        "    query_users(conn)\n"
        "    return fetch_json('/job')\n"
    ),
    "app/local.py": (
        "def only_here():\n"
        "    return 1\n\n\n"
        "def uses_local():\n"
        "    return only_here()\n"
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
    repo = tmp_path_factory.mktemp("pr")
    db = tmp_path_factory.mktemp("prdb") / "g.db"
    _init_repo(repo, PY_FILES)
    index_project(repo, db, "pr")
    return repo, db


def _graph(tmp_path) -> GraphStore:
    st = GraphStore.create(tmp_path / "g.db")
    nodes = [
        Node("function:lib.http.fetch_json", "function", "fetch_json", "lib.http.fetch_json",
             "lib/http.py", 3, 5, "lib.http", lang="python", attrs={"exported": True}),
        Node("function:lib.format.format_money", "function", "format_money", "lib.format.format_money",
             "lib/format.py", 1, 2, "lib.format", lang="python"),
        Node("function:lib.auth.require_user", "function", "require_user", "lib.auth.require_user",
             "lib/auth.py", 1, 4, "lib.auth", lang="python"),
        Node("function:lib.db.query_users", "function", "query_users", "lib.db.query_users",
             "lib/db.py", 1, 2, "lib.db", lang="python"),
        Node("component:ui.Modal", "component", "Modal", "ui.Modal",
             "ui/Modal.vue", 1, 10, "ui", lang="typescript"),
        Node("store:ui.session", "store", "useSession", "ui.session",
             "ui/session.ts", 1, 8, "ui", lang="typescript"),
        Node("class:lib.base.BaseClient", "class", "BaseClient", "lib.base.BaseClient",
             "lib/base.py", 1, 20, "lib.base", lang="python"),
        Node("function:app.api.list_items", "function", "list_items", "app.api.list_items",
             "app/api.py", 5, 9, "app.api", lang="python"),
        Node("function:app.web.page", "function", "page", "app.web.page",
             "app/web.py", 6, 10, "app.web", lang="python"),
        Node("function:jobs.worker.run", "function", "run", "jobs.worker.run",
             "jobs/worker.py", 6, 12, "jobs.worker", lang="python"),
        Node("function:app.local.only_here", "function", "only_here", "app.local.only_here",
             "app/local.py", 1, 2, "app.local", lang="python"),
        Node("http:GET /items", "http", "GET /items", file="lib/http.py", line=4),
        Node("table:users", "table", "users", file="lib/db.py", line=1),
    ]
    edges = [
        Edge("function:app.api.list_items", "function:lib.http.fetch_json", "CALLS", "app/api.py", 8),
        Edge("function:app.web.page", "function:lib.http.fetch_json", "CALLS", "app/web.py", 9),
        Edge("function:jobs.worker.run", "function:lib.http.fetch_json", "CALLS", "jobs/worker.py", 11),
        Edge("function:lib.http.fetch_json", "http:GET /items", "HTTP_CALLS", "lib/http.py", 4),
        Edge("function:app.api.list_items", "function:lib.format.format_money", "CALLS", "app/api.py", 8),
        Edge("function:app.web.page", "function:lib.format.format_money", "CALLS", "app/web.py", 9),
        Edge("function:app.api.list_items", "function:lib.auth.require_user", "CALLS", "app/api.py", 6),
        Edge("function:jobs.worker.run", "function:lib.auth.require_user", "CALLS", "jobs/worker.py", 7),
        Edge("function:app.web.page", "function:lib.db.query_users", "CALLS", "app/web.py", 8),
        Edge("function:jobs.worker.run", "function:lib.db.query_users", "CALLS", "jobs/worker.py", 10),
        Edge("function:lib.db.query_users", "table:users", "READS_TABLE", "lib/db.py", 2),
        Edge("function:app.web.page", "component:ui.Modal", "RENDERS", "app/web.py", 7),
        Edge("function:app.api.list_items", "component:ui.Modal", "RENDERS", "app/api.py", 7),
        Edge("function:app.api.list_items", "store:ui.session", "USES_STORE", "app/api.py", 6),
        Edge("function:jobs.worker.run", "store:ui.session", "USES_STORE", "jobs/worker.py", 8),
        Edge("class:lib.http.HttpClient", "class:lib.base.BaseClient", "EXTENDS", "lib/http.py", 1),
        Edge("function:app.api.list_items", "class:lib.base.BaseClient", "INSTANTIATES", "app/api.py", 5),
        Edge("function:app.web.page", "class:lib.base.BaseClient", "INSTANTIATES", "app/web.py", 6),
        Edge("function:app.local.uses_local", "function:app.local.only_here", "CALLS", "app/local.py", 5),
        Edge("module:app.api", "function:lib.http.fetch_json", "IMPORTS", "app/api.py", 1),
    ]
    # BaseClient callers need the subclass node present for the join; add it.
    nodes.append(Node("class:lib.http.HttpClient", "class", "HttpClient", "lib.http.HttpClient",
                      "lib/http.py", 1, 2, "lib.http", lang="python"))
    nodes.append(Node("function:app.local.uses_local", "function", "uses_local", "app.local.uses_local",
                      "app/local.py", 5, 6, "app.local", lang="python"))
    st.write(nodes, edges)
    st.set_meta(root=str(tmp_path), name="synth")
    return st


def test_infer_categories_from_kind_edges_and_names():
    assert "http_api" in infer_categories("function", "fetch_json", "lib/http.py", None,
                                          {"HTTP_CALLS"}, set())
    assert "ui_component" in infer_categories("component", "Modal", "ui/Modal.vue", None, set(), {"RENDERS"})
    assert "state_store" in infer_categories("store", "useSession", "ui/session.ts", None, set(), {"USES_STORE"})
    assert "state_store" not in infer_categories("method", "getSetting", "app/Models/Store.php", None, set(), set())
    assert "http_api" not in infer_categories(
        "class", "Controller", "app/Http/Controllers/Controller.php",
        "App\\Http\\Controllers\\Controller", set(), set())
    assert "db_query" in infer_categories("function", "query_users", "lib/db.py", None, {"READS_TABLE"}, set())
    assert "auth" in infer_categories("function", "require_user", "lib/auth.py", None, set(), set())
    assert "formatting" in infer_categories("function", "format_money", "lib/format.py", None, set(), set())
    assert "utility" in infer_categories("function", "clamp", "lib/util.py", None, set(), set())


def test_synthetic_ranking_and_filters(tmp_path):
    st = _graph(tmp_path)
    res = discover(st, min_callers=2, limit=20)
    names = [r["name"] for r in res["primitives"]]
    assert "fetch_json" in names
    assert "format_money" in names and "require_user" in names and "query_users" in names
    assert "Modal" in names and "useSession" in names and "BaseClient" in names
    assert "only_here" not in names
    files = [r["fan_in_files"] for r in res["primitives"]]
    assert files == sorted(files, reverse=True)
    fetch = next(r for r in res["primitives"] if r["name"] == "fetch_json")
    assert fetch["fan_in_files"] >= 3
    assert fetch["exported"] is True
    assert "http_api" in fetch["categories"]
    assert fetch["file"] == "lib/http.py" and fetch["line"] == 3
    local = discover(st, min_callers=1, query="only_here")
    assert any(r["name"] == "only_here" and r["fan_in_files"] == 1 for r in local["primitives"])

    scoped = discover(st, path="lib", min_callers=2, limit=20)
    assert all(r["file"].startswith("lib/") for r in scoped["primitives"])
    assert "Modal" not in {r["name"] for r in scoped["primitives"]}

    kinds = discover(st, kind="component", min_callers=1, limit=10)
    assert {r["name"] for r in kinds["primitives"]} == {"Modal"}

    http = discover(st, category="http", min_callers=2, limit=10)
    assert http["primitives"] and all("http_api" in r["categories"] for r in http["primitives"])
    assert "fetch_json" in {r["name"] for r in http["primitives"]}

    q = discover(st, query="format", min_callers=1, limit=10)
    assert "format_money" in {r["name"] for r in q["primitives"]}
    assert "fetch_json" not in {r["name"] for r in q["primitives"]}

    auth = discover(st, category="auth", min_callers=2)
    assert "require_user" in {r["name"] for r in auth["primitives"]}
    dbq = discover(st, category="db_query", min_callers=2)
    assert "query_users" in {r["name"] for r in dbq["primitives"]}

    js = json.loads(format_result(res, "json"))
    assert js["count"] == len(res["primitives"])
    text = format_result(res, "text")
    assert text.startswith("# primitives") and "fetch_json" in text


def test_indexed_fixture_ranks_shared_helpers(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    res = discover(st, min_callers=2, limit=20)
    names = [r["name"] for r in res["primitives"]]
    assert "fetch_json" in names
    assert "clamp" in names
    assert "format_money" in names
    # used from a single file
    assert "only_here" not in names
    assert "once_used" not in names
    fetch = next(r for r in res["primitives"] if r["name"] == "fetch_json")
    clamp = next(r for r in res["primitives"] if r["name"] == "clamp")
    assert fetch["fan_in_files"] >= 3
    assert clamp["fan_in_files"] >= 3
    files = [r["fan_in_files"] for r in res["primitives"]]
    assert files == sorted(files, reverse=True)

    lib = discover(st, path="lib", min_callers=2)
    assert lib["primitives"]
    assert all((r["file"] or "").startswith("lib/") for r in lib["primitives"])

    fns = discover(st, kind="function", min_callers=2)
    assert all(r["kind"] == "function" for r in fns["primitives"])

    http = discover(st, category="http_api", min_callers=1, limit=20)
    assert any(r["name"] == "fetch_json" for r in http["primitives"])

    q = discover(st, query="money", min_callers=1)
    assert any(r["name"] == "format_money" for r in q["primitives"])

    auth = discover(st, query="auth", min_callers=1)
    assert any(r["name"] == "require_user" for r in auth["primitives"])


def test_cli_text_json_and_errors(pyfix, tmp_path):
    repo, db = pyfix
    proc = _cli(repo, db, "primitives", "--min-callers", "2", "--limit", "10")
    assert proc.returncode == 0, proc.stderr
    assert "# primitives" in proc.stdout
    assert "fetch_json" in proc.stdout or "clamp" in proc.stdout
    js = _cli(repo, db, "primitives", "--format", "json", "--path", "lib", "--category", "utility")
    assert js.returncode == 0, js.stderr
    payload = json.loads(js.stdout)
    assert payload["path"] == "lib"
    assert all((r["file"] or "").startswith("lib/") for r in payload["primitives"])
    bad = _cli(repo, db, "primitives", "--category", "not-a-real-tag")
    assert bad.returncode == 2
    missing = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "primitives", "--db", str(tmp_path / "nope.db")],
        cwd=repo, capture_output=True, text=True)
    assert missing.returncode == 2


def test_pack_includes_area_primitives_within_budget(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    res = pack(st, target="app.api.list_items", budget=4000, root=str(repo))
    assert res["tokens_used"] <= res["budget"] == 4000
    assert estimate_tokens(res["markdown"]) <= 4000
    lib = pack(st, target="lib.http.fetch_json", budget=4000, root=str(repo))
    assert lib["tokens_used"] <= 4000
    area = for_area(st, ["lib/http.py"], limit=8, min_callers=2)
    assert area, "lib/ should expose reused helpers besides the seed"
    hinted = {p["name"] for p in lib.get("primitives") or []}
    assert hinted & {r["name"] for r in area}
    if not lib["omitted"].get("primitives"):
        assert "## primitives" in lib["markdown"]
        assert "primitive " in lib["markdown"]
    tight = pack(st, target="lib.http.fetch_json", budget=80, root=str(repo))
    assert tight["tokens_used"] <= 80
    assert estimate_tokens(tight["markdown"]) <= 80
    assert "confidence:" in res["markdown"]


def test_mcp_primitives(pyfix):
    repo, db = pyfix
    from cg_code_graph import mcp_server as M
    old = dict(M.STATE)
    M.STATE.update(db=str(db), root=str(repo))
    try:
        import asyncio
        res = asyncio.run(M.server.call_tool("primitives", {"min_callers": 2, "limit": 10}))
        txt = res.content[0].text
        assert "# primitives" in txt
        packed = asyncio.run(M.server.call_tool(
            "primitives", {"path": "lib", "category": "http_api", "format": "json"}))
        payload = json.loads(packed.content[0].text)
        assert payload["path"] == "lib"
        tools = asyncio.run(M.server.list_tools())
        names = {t.name for t in tools}
        assert "primitives" in names
        desc = next(t.description for t in tools if t.name == "primitives")
        assert desc.startswith("Use ")
        bad = asyncio.run(M.server.call_tool("primitives", {"category": "nope"}))
        assert "unknown category" in bad.content[0].text
    finally:
        M.STATE.clear()
        M.STATE.update(old)


def test_unknown_kind_raises(tmp_path):
    st = _graph(tmp_path)
    with pytest.raises(ValueError, match="unknown kind"):
        discover(st, kind="route")
