"""PR overlay (`--overlay`) and per-result `stale: re-read` marks."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed (the fixture repo is a git repository)")

A = {
    "app/__init__.py": "",
    "app/calc.py": "class Calc:\n    def add(self, x):\n        return x + 1\n\n    def sub(self, x):\n        return x - 1\n",
    # calls double(), which only exists after commit B; this file does not change in B
    "app/svc.py": "from app.calc import Calc\n\n\ndef run():\n    c = Calc()\n    return c.add(1) + c.double(2)\n",
    "app/other.py": "from app.calc import Calc\n\n\ndef other():\n    return Calc().sub(3)\n",
}
B_CALC = ("class Calc:\n    def add(self, x):\n        return x + 1\n\n    def sub(self, x):\n        return x - 2\n\n"
          "    def double(self, x):\n        return self.add(x) * 2\n")


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                           "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = tmp_path / "r"
    for rel, body in A.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    (r / "app/calc.py").write_text(B_CALC)
    _git(r, "commit", "-qam", "B")
    return r, db


def _cg(repo, *args, env=None):
    e = {**os.environ, **(env or {})}
    e.pop("CG_OVERLAY", None) if not (env and "CG_OVERLAY" in env) else None
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *args], cwd=repo, capture_output=True, text=True, env=e)


def _digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_overlay_finds_new_method_and_its_unchanged_caller(repo):
    r, db = repo
    before = _digest(db)
    proc = _cg(r, "diff-impact", "HEAD~1", "--db", str(db), "--overlay", "--json")
    assert proc.returncode == 0, proc.stderr
    assert "cg: overlay 1 changed file(s)" in proc.stderr
    res = json.loads(proc.stdout)
    by = {c["name"]: c for c in res["changed"]}
    assert by["double"].get("new_in_pr") is True and not by["double"].get("new")
    assert "new_in_pr" not in by["sub"]
    callers = {(c["name"], c["via"]) for c in res["callers"]}
    assert ("run", "app.calc.Calc.double") in callers           # app/svc.py is unchanged
    assert ("other", "app.calc.Calc.sub") in callers
    assert "add" in {c["name"] for c in res["callees"]}
    assert res["freshness"]["overlay"]["files"] == 1
    assert _digest(db) == before                                  # the main DB is never modified
    text = _cg(r, "diff-impact", "HEAD~1", "--db", str(db), "--overlay")
    assert "(cached)" in text.stderr
    lines = text.stdout.splitlines()
    assert lines[0].endswith("ok: overlay re-indexed 1 changed file at head (all results current)")
    assert "  app/calc.py:8  double  (method)  (new in PR)" in lines
    assert "stale: re-read" not in text.stdout


def test_without_overlay_new_method_is_not_in_graph(repo):
    r, db = repo
    out = _cg(r, "diff-impact", "HEAD~1", "--db", str(db)).stdout
    assert "  app/calc.py:8  double  (new, not in graph)" in out.splitlines()


def test_overlay_failure_falls_back(repo):
    r, db = repo
    proc = _cg(r, "diff-impact", "HEAD~1", "--db", str(db), "--overlay", env={"CG_OVERLAY_FAIL": "1"})
    assert proc.returncode == 0
    assert "overlay failed" in proc.stderr and "showing results without it" in proc.stderr
    assert "  app/calc.py:8  double  (new, not in graph)" in proc.stdout.splitlines()
    s = _cg(r, "search", "double", "--db", str(db), "--overlay", env={"CG_OVERLAY_FAIL": "1"})
    assert s.returncode == 0 and "overlay failed" in s.stderr


def test_search_impact_snippet_with_overlay(repo):
    r, db = repo
    assert "method:app.calc.Calc.double" not in _cg(r, "search", "double", "--db", str(db)).stdout
    s = _cg(r, "search", "double", "--db", str(db), "--overlay")
    assert s.returncode == 0 and "method:app.calc.Calc.double  app/calc.py:8" in s.stdout
    assert "stale: re-read" not in s.stdout
    imp = _cg(r, "impact", "app.calc.Calc.double", "--db", str(db), "--overlay")
    assert imp.returncode == 0 and "run" in imp.stdout
    env = _cg(r, "snippet", "app.calc.Calc.double", "--db", str(db), env={"CG_OVERLAY": "1"})
    assert env.returncode == 0 and "return self.add(x) * 2" in env.stdout


def test_stale_marks_only_on_changed_files(repo):
    r, db = repo
    out = _cg(r, "search", "app", "--db", str(db), "--limit", "50").stdout.splitlines()
    calc = [ln for ln in out if "app/calc.py" in ln]
    rest = [ln for ln in out if "app/calc.py" not in ln and ln.strip()]
    assert calc and all(ln.endswith("stale: re-read") for ln in calc)
    assert rest and not any("stale" in ln for ln in rest)
    nodes = json.loads(_cg(r, "search", "app", "--db", str(db), "--limit", "50", "--json").stdout)["nodes"]
    assert {n["file"] for n in nodes if n.get("stale")} == {"app/calc.py"}
    assert all(not n.get("stale") for n in nodes if n["file"] != "app/calc.py")


def test_diff_impact_marks_hits_in_changed_files(repo):
    r, db = repo
    # working tree only: a new function in other.py; other() itself is unchanged but its file is not
    (r / "app/other.py").write_text(A["app/other.py"] + "\n\ndef extra():\n    return 0\n")
    out = _cg(r, "diff-impact", "HEAD~1", "--db", str(db)).stdout.splitlines()
    other = [ln for ln in out if ln.startswith("  app/other.py:5  other")]
    assert other and all(ln.endswith("stale: re-read") for ln in other)
    assert not any(ln.startswith("  app/svc.py") and "stale" in ln for ln in out)


def test_no_marks_without_commit(repo, tmp_path):
    r, db = repo
    plain = tmp_path / "plain.db"
    shutil.copy(db, plain)
    st = GraphStore(plain)
    st.db.execute("DELETE FROM meta WHERE key IN ('commit', 'git_head')")
    st.db.commit()
    for stamp in (tmp_path / ".cg-head", Path(str(plain) + ".cg-head")):
        if stamp.exists():
            stamp.unlink()
    lines = _cg(r, "search", "Calc", "--db", str(plain)).stdout
    if (tmp_path / ".cg-head").exists():
        pytest.skip("a directory stamp names the copy")
    assert "stale" not in lines


def test_deleted_file_drops_its_caller(repo):
    r, db = repo
    _git(r, "rm", "-q", "app/other.py")
    _git(r, "commit", "-qm", "C")
    res = json.loads(_cg(r, "diff-impact", "HEAD~2", "--db", str(db), "--overlay", "--json").stdout)
    assert "other" not in {c["name"] for c in res["callers"]}
    assert "run" in {c["name"] for c in res["callers"]}


def test_mcp_marks_and_freshness(repo, monkeypatch):
    r, db = repo
    from cg_code_graph import mcp_server as M
    old = dict(M.STATE)
    try:
        M.STATE.update(db=str(db), root=str(r), multi=False, registry=None)
        M._STALE["key"] = None
        out = M.search("Calc")
        assert "double" in out
        assert "stale: re-read" not in out
        assert "index note:" not in out
        monkeypatch.setenv("CG_NO_AUTO_REFRESH", "1")
        (r / "app/calc.py").write_text(B_CALC.replace("x - 2", "x - 3"))
        from cg_code_graph import fresh as F
        F._CACHE.clear()
        M._STALE["key"] = None
        marked = M.search("Calc")
        calc = [ln for ln in marked.splitlines() if "app/calc.py" in ln]
        assert calc and all(ln.endswith("stale: re-read") for ln in calc)
        assert not any("stale: re-read" in ln for ln in marked.splitlines() if "app/svc.py" in ln)
        fr = M.search.structured("Calc").get("freshness")
        assert fr and fr["status"] == "behind" and fr["stale_files"] == 1
    finally:
        M.STATE.clear()
        M.STATE.update(old)
        M._STALE["key"] = None
