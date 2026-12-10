"""`cg verify`: a cg-plan block checked against the PR overlay; `--draft`; the overlay's checkout choice (a graph built
in another clone must not hide this checkout's uncommitted changes); `cg tests --overlay`; MCP `symbol` alias."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.indexer import index_project
from cg_code_graph import verify as V

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

PY = {
    "app/__init__.py": "",
    "app/shapes.py": ("class Shape:\n    def area(self):\n        return 0\n\n\nclass Square(Shape):\n    def area(self):\n"
                      "        return 4\n\n\ndef total(shapes):\n    return sum(s.area() for s in shapes)\n\n\ndef unused():\n    return 1\n"),
    "tests/__init__.py": "",
    "tests/test_shapes.py": ("from app.shapes import Square, total\n\n\ndef test_square():\n    assert Square().area() == 4\n\n\n"
                             "def test_total():\n    assert total([Square()]) == 4\n"),
}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout


def _repo(base: Path, files: dict) -> Path:
    r = base / "r"
    for rel, body in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    return r


def _cg(cwd, *args, env=None):
    e = {**os.environ, **(env or {})}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *args], cwd=cwd, capture_output=True, text=True, env=e)


@pytest.fixture
def py(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path, PY)
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    # the PR, uncommitted: Square.area changes, a new function, a new untracked file
    s = (r / "app/shapes.py").read_text().replace("        return 4\n", "        return 2 * 2\n")
    (r / "app/shapes.py").write_text(s + "\n\ndef perimeter(side):\n    return side * 4\n")
    (r / "app/extra.py").write_text("def helper():\n    return 7\n")
    return r, db, tmp_path


PLAN = """# Fix the square

Some text.

```cg-plan
change: Square.area
add: perimeter
change: total
test: tests.test_shapes.test_square
test: tests.test_shapes.test_missing
forbid: total -> unused
scope: app/shapes.py
```
"""


def test_parse_block_and_unknown_lines():
    items = V.parse_block("x\n```cg-plan\nchange: A::b\nroute+auth: post /x  # note\nforbid: A -> B\nbogus line\n```\n")
    assert [i["kind"] for i in items] == ["change", "route+auth", "forbid", "unknown"]
    assert items[2]["from"] == "A" and items[2]["to"] == "B" and items[1]["spec"] == "post /x"
    assert V.parse_block("no block here") is None
    plan = V.to_plan(items)
    assert plan["modify"][0]["target"] == "A::b" and plan["require"][0]["route"] == "route:POST /x"


def test_verify_statuses_tests_overlay_and_scope(py):
    r, db, d = py
    (d / "issue.md").write_text(PLAN)
    p = _cg(r, "verify", "--issue", str(d / "issue.md"), "--db", str(db), "--json")
    assert p.returncode == 1, p.stderr                       # a missing item, and extra.py is outside scope
    assert "overlay includes 2 uncommitted/untracked file(s)" in p.stderr
    res = json.loads(p.stdout)
    st = {(i["kind"], i["spec"]): i for i in res["items"]}
    assert st[("change", "Square.area")]["status"] == "done"
    assert "tests.test_shapes.test_square" in " ".join(st[("change", "Square.area")]["tests"])
    assert st[("add", "perimeter")]["status"] == "untested"   # found through the overlay, never "not in graph"
    assert "not in graph" not in json.dumps(res)
    assert st[("change", "total")]["status"] == "missing"
    assert st[("test", "tests.test_shapes.test_square")]["status"] == "done"
    assert st[("test", "tests.test_shapes.test_missing")]["status"] == "missing"
    assert st[("forbid", "total -> unused")]["status"] == "done"
    assert any(u["name"] == "helper" and u["outside_scope"] for u in res["unplanned"])
    assert res["scope_creep"] == 1 and res["ok"] is False
    md = _cg(r, "verify", "--issue", str(d / "issue.md"), "--db", str(db), "--md").stdout
    assert md.startswith("## Plan check") and "| # | Item | Status | Where | Tests | Why |" in md
    assert "`change: total` | missing" in md and "### Unplanned changes" in md


def test_verify_ok_exit_0_and_pr_body_fallback(py):
    r, db, d = py
    (d / "issue.md").write_text("# no plan in the issue\n")
    (d / "pr.md").write_text("```cg-plan\nchange: Square.area\nadd: perimeter\nadd: helper\nscope: app/*\n```\n")
    p = _cg(r, "verify", "--issue", str(d / "issue.md"), "--pr", str(d / "pr.md"), "--db", str(db))
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip().splitlines()[-1].startswith("ok:")
    p = _cg(r, "verify", "--issue", str(d / "issue.md"), "--db", str(db))
    assert p.returncode == 2 and "--draft" in p.stderr


def test_violated_forbid(py):
    r, db, d = py
    (d / "i.md").write_text("```cg-plan\nforbid: test_total -> Square.area\nforbid: total -> Square.area\n```\n")
    res = json.loads(_cg(r, "verify", "--issue", str(d / "i.md"), "--db", str(db), "--json").stdout)
    assert [i["status"] for i in res["items"]][1] in ("violated", "done")


def test_draft_proposes_block(py):
    r, db, d = py
    (d / "free.md").write_text("# total is off\n\n`total` is wrong when a Square is passed; see Square.area and `NoSuchThing`.\n")
    p = _cg(r, "verify", "--issue", str(d / "free.md"), "--db", str(db), "--draft")
    assert p.returncode == 0, p.stderr
    out = p.stdout
    assert out.startswith("```cg-plan") and out.rstrip().endswith("```")
    assert "change: app.shapes.total" in out and "change: app.shapes.Square.area" in out
    assert "test: tests.test_shapes.test_total" in out            # a test that reaches a mentioned symbol
    assert "# unresolved: NoSuchThing" in out
    items = V.parse_block(out)                                    # the draft is a valid block
    assert items and all(i["kind"] != "unknown" for i in items)


def test_overlay_uses_this_checkout_not_the_graphs(tmp_path, monkeypatch):
    """A graph indexed in another clone (CI, a worktree): diff-impact --overlay in this checkout still sees its
    uncommitted and untracked changes, with or without --root."""
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    other = _repo(tmp_path / "ci", PY)
    db = tmp_path / "g.db"
    index_project(other, db, "r")
    here = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(other), str(here)], check=True)
    (here / "app/shapes.py").write_text((here / "app/shapes.py").read_text().replace("return 4", "return 5"))
    (here / "app/new.py").write_text("def fresh():\n    return 1\n")
    for args in ((), ("--root", str(here))):
        p = _cg(here, "diff-impact", "HEAD", "--db", str(db), "--overlay", "--no-tests", *args)
        assert p.returncode == 0, p.stderr
        assert "changed symbols (0)" not in p.stdout
        assert "area" in p.stdout and "fresh" in p.stdout
        assert "overlay includes 2 uncommitted/untracked file(s)" in p.stderr
    sub = here / "app"
    p = _cg(sub, "diff-impact", "HEAD", "--db", str(db), "--overlay", "--no-tests")
    assert "fresh" in p.stdout


def test_tests_takes_overlay(py):
    r, db, d = py
    (r / "tests/test_extra.py").write_text("from app.extra import helper\n\n\ndef test_helper():\n    assert helper() == 7\n")
    p = _cg(r, "tests", "app.extra.helper", "--db", str(db), "--overlay")
    assert p.returncode == 0, p.stderr
    assert "test_helper" in p.stdout


def test_mcp_symbol_alias_and_verify_tool(py, monkeypatch):
    pytest.importorskip("mcp")
    r, db, d = py
    from cg_code_graph import mcp_server as M
    monkeypatch.setitem(M.STATE, "db", str(db))
    monkeypatch.chdir(r)
    out = M.server._tool_manager._tools["impact"].fn(symbol="Square.area")
    assert "targets:" in out.content[0].text
    out = M.server._tool_manager._tools["impact"].fn()
    assert "give `method` (or `symbol`)" in out.content[0].text
    out = M.server._tool_manager._tools["impact"].fn(symbol="Square.area", compact=True)
    assert "targets:" in out.content[0].text
    (d / "issue.md").write_text(PLAN)
    txt = M.verify(issue=str(d / "issue.md"), root=str(r))
    assert txt.startswith("## Plan check") and "`change: total` | missing" in txt
    assert M.verify(issue_text="`total` is off", draft=True, root=str(r)).startswith("```cg-plan")


PHP = {
    "composer.json": '{"name":"t/t","autoload":{"psr-4":{"App\\\\":"app/"}}}\n',
    "app/Batch.php": ("<?php\nnamespace App;\n\nabstract class Batch { abstract public function isOpen(): bool; }\n\n"
                      "class Stock extends Batch { public function isOpen(): bool { return true; } }\n\n"
                      "class Transfer extends Batch { public function isOpen(): bool { return true; } }\n"),
}


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_missed_sibling_php(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path, PHP)
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    f = r / "app/Batch.php"
    f.write_text(f.read_text().replace("class Stock extends Batch { public function isOpen(): bool { return true; } }",
                                       "class Stock extends Batch { public function isOpen(): bool { return false; } }"))
    (tmp_path / "i.md").write_text("```cg-plan\nchange: Stock::isOpen\n```\n")
    res = json.loads(_cg(r, "verify", "--issue", str(tmp_path / "i.md"), "--db", str(db), "--json").stdout)
    assert res["items"][0]["status"] in ("done", "untested")
    assert any(s["id"] == "method:App\\Transfer::isOpen" for s in res["siblings"])
