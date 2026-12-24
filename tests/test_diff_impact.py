"""`cg diff-impact`: the review scope of a git diff, read from a prebuilt graph."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.model import Edge, Node
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed (the fixture repo is a git repository)")

BASE = {
    "requirements.txt": "flask\n",
    "app/__init__.py": "",
    "app/util.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n",
    "app/svc.py": "from app.util import a, b\n\n\ndef use_a():\n    return a()\n\n\ndef use_b():\n    return b()\n",
    "app/cli.py": "from app.svc import use_a\n\n\ndef main():\n    print(use_a())\n",
    "app/web.py": ("from flask import Flask\nfrom app.svc import use_b\n\napp = Flask(__name__)\n\n\n"
                   "@app.route(\"/orders\", methods=[\"GET\"])\ndef list_orders():\n    return {\"n\": use_b()}\n"),
    "tests/test_svc.py": "from app.svc import use_a\n\n\ndef test_use_a():\n    assert use_a() == 1\n",
}
# the change: a() returns another value (1 line, with 3 lines added above it so new-side numbers shift),
# list_orders changes, a line is inserted inside use_b, and a new function c() appears
CHANGE = {
    "app/svc.py": BASE["app/svc.py"].replace("def use_b():\n", "def use_b():\n    x = 1\n"),
    "app/util.py": "# one\n# two\n# three\ndef a():\n    return 10\n\n\ndef b():\n    return 2\n\n\ndef c():\n    return 3\n",
    "app/web.py": BASE["app/web.py"].replace("use_b()}", "use_b(), \"ok\": True}"),
}


def _git(repo, *args):
    cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def _write(repo, files):
    for rel, body in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)


def _repo(tmp_path, name="r"):
    repo = tmp_path / name
    repo.mkdir()
    _write(repo, BASE)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    return repo


def _change(repo):
    _write(repo, CHANGE)
    _git(repo, "commit", "-qam", "change")


def _cli(repo, db, *args):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "diff-impact", *args, "--db", str(db)],
                          cwd=repo, capture_output=True, text=True)


def _json(repo, db, *args):
    proc = _cli(repo, db, *args, "--json")
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def at_base(tmp_path_factory):
    """Graph built at the base commit; the change is committed after it (the review case)."""
    tmp = tmp_path_factory.mktemp("di_base")
    repo = _repo(tmp)
    db = tmp / "g.db"
    index_project(repo, db, "r")
    _change(repo)
    return repo, db


@pytest.fixture(scope="module")
def at_head(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("di_head")
    repo = _repo(tmp)
    _change(repo)
    db = tmp / "g.db"
    index_project(repo, db, "r")
    return repo, db


def _names(rows):
    return {r["name"] for r in rows}


def test_graph_at_base_maps_old_lines(at_base):
    repo, db = at_base
    res = _json(repo, db, "main~1", "main")
    assert res["freshness"]["status"] == "ok" and res["side"] == "old"
    changed = {r["name"] for r in res["changed"] if not r.get("new")}
    assert changed == {"a", "list_orders", "use_b"}
    new = [r for r in res["changed"] if r.get("new")]
    assert [(r["file"], r["name"]) for r in new] == [("app/util.py", "c")]
    assert {"use_a"} <= _names(res["callers"])
    assert "b" in _names(res["callees"])          # use_b -> b
    assert "use_b" not in _names(res["callees"])  # a changed symbol is listed once, under changed
    assert [t["file"] for t in res["tests"]] == ["tests/test_svc.py"]


def test_text_output(at_base):
    repo, db = at_base
    proc = _cli(repo, db, "main~1")
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    head8 = _git(repo, "rev-parse", "HEAD")[:8]
    base8 = _git(repo, "rev-parse", "HEAD~1")[:8]
    assert lines[0] == f"graph {base8} head {head8} ok"
    assert "  app/util.py:1  a  (function)" in lines
    assert any(ln.startswith("  app/util.py:12  c  (new, not in graph)") for ln in lines)
    assert any(ln.startswith("  app/svc.py:5  use_a  (function)") and "-> app.util.a" in ln for ln in lines)
    assert any(ln.startswith("  tests/test_svc.py:") for ln in lines)
    assert "clients" not in proc.stdout
    assert "def " not in proc.stdout          # no source bodies


def test_graph_at_head_maps_new_lines(at_head):
    repo, db = at_head
    res = _json(repo, db, "HEAD~1")
    assert res["side"] == "new" and res["freshness"]["status"] == "ok"
    assert {r["name"] for r in res["changed"]} == {"a", "c", "list_orders", "use_b"}
    assert not [r for r in res["changed"] if r.get("new")]


def test_depth_two_and_hops(at_base):
    repo, db = at_base
    one = _json(repo, db, "main~1", "main")
    two = _json(repo, db, "main~1", "main", "--depth", "2")
    assert "main" not in _names(one["callers"])
    hop2 = [r for r in two["callers"] if r["name"] == "main"]
    assert hop2 and hop2[0]["hop"] == 2 and hop2[0]["file"] == "app/cli.py"
    assert "main" in _names(two["callers"]) and "main" not in _names(one["callers"])


def test_deep_paths_config(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".cg.yaml").write_text("diff_impact:\n  deep_paths: [\"app/util.py\"]\n")
    _git(repo, "add", ".cg.yaml")
    _git(repo, "commit", "-qm", "cfg")
    db = tmp_path / "g.db"
    index_project(repo, db, "r")
    _change(repo)
    res = _json(repo, db, "HEAD~1", "HEAD")
    by = {r["name"]: r for r in res["changed"] if not r.get("new")}
    assert by["a"]["depth"] == 2 and by["a"]["deep"] is True
    assert by["list_orders"]["depth"] == 1
    assert "main" in _names(res["callers"])
    proc = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "config", "show", str(repo)],
                          capture_output=True, text=True)
    assert "diff_impact.deep_paths" in proc.stdout and "app/util.py" in proc.stdout


def test_bad_deep_paths_config(tmp_path):
    from cg_code_graph.config import ConfigError, parse
    with pytest.raises(ConfigError):
        parse({"diff_impact": {"deep_paths": 3}})
    with pytest.raises(ConfigError):
        parse({"diff_impact": {"depth": 2}})
    assert parse({"diff_impact": {"deep_paths": "Ledger"}})["diff_impact"] == {"deep_paths": ["Ledger"]}


def test_limit_truncates(at_base):
    repo, db = at_base
    proc = _cli(repo, db, "main~1", "main", "--limit", "2", "--depth", "2")
    assert proc.returncode == 0
    hits = [ln for ln in proc.stdout.splitlines() if ln.startswith("  ") and "more (use --limit)" not in ln
            and ln.strip() != "(none)"]
    assert len(hits) == 2
    assert "more (use --limit)" in proc.stdout
    res = _json(repo, db, "main~1", "main", "--limit", "2", "--depth", "2")
    assert sum(res["truncated"].values()) > 0
    assert sum(len(res[k]) for k in ("changed", "callers", "callees", "tests", "clients")) == 2


def test_no_tests(at_base):
    repo, db = at_base
    proc = _cli(repo, db, "main~1", "main", "--no-tests")
    assert proc.returncode == 0 and "\ntests (" not in proc.stdout
    assert _json(repo, db, "main~1", "main", "--no-tests")["tests"] == []


def test_behind_flags_drift(tmp_path):
    repo = _repo(tmp_path)
    db = tmp_path / "g.db"
    index_project(repo, db, "r")
    graph8 = _git(repo, "rev-parse", "HEAD")[:8]
    # main moved on after the graph was built, then the reviewed change
    (repo / "app/cli.py").write_text(BASE["app/cli.py"] + "\n\ndef later():\n    return 0\n")
    _git(repo, "commit", "-qam", "drift")
    _change(repo)
    proc = _cli(repo, db, "HEAD~1", "HEAD")
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[0] == f"graph {graph8} head {_git(repo, 'rev-parse', 'HEAD')[:8]} behind: 1 file changed since graph (marked stale; all other results current)"
    assert "  app/cli.py" in lines
    fr = _json(repo, db, "HEAD~1", "HEAD")["freshness"]
    assert fr["status"] == "behind" and fr["files"] == ["app/cli.py"]


def test_one_commit_behind_is_ok(at_base):
    repo, db = at_base
    # graph at base, head is the change: the PR's own files are not drift
    res = _json(repo, db, "HEAD~1", "HEAD")
    assert res["freshness"]["status"] == "ok"


def test_graph_unknown(tmp_path):
    repo = _repo(tmp_path)
    db = tmp_path / "g.db"
    index_project(repo, db, "r")
    st = GraphStore(db)
    st.db.execute("DELETE FROM meta WHERE key IN ('commit', 'git_head')")
    st.db.commit()
    for stamp in (tmp_path / ".cg-head", Path(str(db) + ".cg-head")):
        if stamp.exists():
            stamp.unlink()
    _change(repo)
    proc = _cli(repo, db, "HEAD~1")
    assert proc.returncode == 0
    assert proc.stdout.splitlines()[0] == f"graph unknown head {_git(repo, 'rev-parse', 'HEAD')[:8]}"


def test_working_tree_and_untracked(at_head):
    repo, db = at_head
    (repo / "app/brand_new.py").write_text("def fresh():\n    return 1\n")
    try:
        res = _json(repo, db, "HEAD")
        assert [(r["file"], r["name"]) for r in res["changed"] if r.get("new")] == [("app/brand_new.py", "fresh")]
    finally:
        (repo / "app/brand_new.py").unlink()


def test_errors(at_base, tmp_path):
    repo, db = at_base
    bad = _cli(repo, db, "no-such-rev")
    assert bad.returncode == 2 and "unknown git revision 'no-such-rev'" in bad.stderr
    missing = _cli(repo, tmp_path / "none.db", "HEAD~1")
    assert missing.returncode == 2 and "no graph at" in missing.stderr
    assert _cli(repo, db, "HEAD~1", "--clients", str(tmp_path / "none.db")).returncode == 2


def test_clients_from_linked_db(at_base, tmp_path):
    repo, db = at_base
    linked = GraphStore.create(tmp_path / "linked.db")
    linked.write(
        [Node(id="route:GET /orders", kind="route", name="GET /orders", file="api/app/web.py", line=7),
         Node(id="function:app.web.list_orders", kind="function", name="list_orders", file="api/app/web.py", line=8),
         Node(id="http:GET /orders", kind="http", name="GET /orders", attrs={"method": "GET", "path": "/orders"}),
         Node(id="function:src/orders.ts#loadOrders", kind="function", name="loadOrders", file="web/src/orders.ts", line=1)],
        [Edge(src="route:GET /orders", dst="function:app.web.list_orders", kind="ROUTES_TO", confidence="resolved"),
         Edge(src="http:GET /orders", dst="route:GET /orders", kind="MATCHES_ROUTE", confidence="resolved"),
         Edge(src="function:src/orders.ts#loadOrders", dst="http:GET /orders", kind="HTTP_CALLS",
              file="web/src/orders.ts", line=2, confidence="resolved")])
    linked.db.close()
    res = _json(repo, db, "main~1", "main", "--clients", str(tmp_path / "linked.db"))
    assert [(c["file"], c["line"], c["name"], c["endpoint"]) for c in res["clients"]] == [
        ("web/src/orders.ts", 2, "loadOrders", "GET /orders")]
    proc = _cli(repo, db, "main~1", "main", "--clients", str(tmp_path / "linked.db"))
    assert "  web/src/orders.ts:2  loadOrders  (function)  GET /orders -> " in proc.stdout
