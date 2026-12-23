"""MCP `check(diff=..., since=...)` runs the structural diff gate."""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from cg_code_graph.indexer import index_project

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

G = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
FILES = {
    "pyproject.toml": '[project]\nname = "gate"\nversion = "0"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    ".gitignore": "out/\n",
    "app/__init__.py": "",
    "app/util.py": "def add(a, b):\n    return a + b\n",
    "app/svc.py": "from app.util import add\n\ndef total():\n    return add(1, 2)\n",
    "tests/test_svc.py": "from app.svc import total\n\ndef test_total():\n    assert total() == 3\n",
}


def _git(repo: Path, *args):
    subprocess.run(["git", "-C", str(repo), *G, *args], check=True, capture_output=True)


@pytest.fixture
def mcp_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = tmp_path / "gate"
    for rel, body in FILES.items():
        p = r / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "gate")
    from cg_code_graph import mcp_server as M
    M.configure(single_db=str(r / "out/graph.db"))
    M.STATE["root"] = str(r)
    yield M, r
    importlib.reload(M)


def test_mcp_check_diff_clean_and_mismatch(mcp_repo):
    mcp, repo = mcp_repo
    (repo / "app/util.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    text = mcp.check(diff="")
    assert "check: PASS" in text
    assert "affected tests:" in text
    js = json.loads(mcp.check(diff="", format="json"))
    assert js["mode"] == "diff" and js["ok"] is True
    assert js["affected_tests"]["tests"]

    (repo / "app/util.py").write_text("def add(a, b, c):\n    return a + b + c\n", encoding="utf-8")
    bad = json.loads(mcp.check(diff="", format="json"))
    assert bad["ok"] is False
    assert any(f["rule"] == "signature_mismatch" for f in bad["findings"])
    sarif = json.loads(mcp.check(diff="", format="sarif"))
    assert sarif["version"] == "2.1.0"
    assert sarif["runs"][0]["results"]


def test_mcp_check_since_and_default_still_works(mcp_repo):
    mcp, repo = mcp_repo
    sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    (repo / "app/util.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    out = mcp.check(since=sha, format="json")
    data = json.loads(out)
    assert data["mode"] == "diff"
    legacy = mcp.check(base="main")
    assert "check: PASS" in legacy or "check: FAIL" in legacy
    assert "fail-on" not in legacy
