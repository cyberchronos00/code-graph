"""`cg check`: pre-PR pass/fail gate. Fixtures are written from scratch in a temp dir."""
import asyncio
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
G = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

SHOP = {
    ".gitignore": "out/\n*.db\n*.db-wal\n*.db-shm\n",
    "shop/__init__.py": "",
    "shop/base.py": "class Store:\n    def save(self):\n        return 0\n",
    "shop/orders.py": "from shop.base import Store\n\nclass OrderStore(Store):\n    def save(self):\n        return 1\n",
    "shop/cart.py": "from shop.base import Store\n\nclass CartStore(Store):\n    def save(self):\n        return 2\n",
    "shop/util.py": "def ping():\n    return 'pong'\n",
}


def _git(repo: Path, *args):
    subprocess.run(["git", "-C", str(repo), *G, *args], check=True, capture_output=True)


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def _repo(tmp: Path, name: str = "shop") -> Path:
    r = _write(tmp / name, SHOP)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "shop")
    return r


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=cwd, capture_output=True, text=True, env=e)


def _edit(repo: Path, rel: str, old: str, new: str):
    p = repo / rel
    p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


@pytest.fixture
def shop(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    return _repo(tmp_path)


def test_clean_pass(shop):
    _edit(shop, "shop/util.py", "return 'pong'", "return 'pong!'")
    p = _cg(shop, "check", "--base", "main")
    assert p.returncode == 0, p.stderr + p.stdout
    assert "check: PASS" in p.stdout
    assert "ping" in p.stdout
    assert "shop/util.py" in p.stdout
    assert "graph.db" not in p.stdout
    assert "affects" in p.stdout or "changed symbols" in p.stdout


def test_new_finding_fails(shop):
    _edit(shop, "shop/orders.py", "return 1", "return 11")
    p = _cg(shop, "check", "--base", "main")
    assert p.returncode == 1, p.stderr + p.stdout
    assert "check: FAIL" in p.stdout
    assert "sibling" in p.stdout or "CartStore" in p.stdout
    assert "new findings" in p.stdout


def test_already_on_base_ignored_unless_all(tmp_path, monkeypatch):
    """main moves OrderStore.save after the branch point; the PR only changes ping."""
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path)
    _git(r, "checkout", "-q", "-b", "pr")
    _edit(r, "shop/util.py", "return 'pong'", "return 'pong!'")
    _git(r, "commit", "-qam", "B")
    _git(r, "checkout", "-q", "main")
    _edit(r, "shop/orders.py", "return 1", "return 11")
    _git(r, "commit", "-qam", "C")
    index_project(r, r / "out/graph.db", "shop")
    _git(r, "checkout", "-q", "pr")

    default = _cg(r, "check", "--base", "main")
    assert default.returncode == 0, default.stderr + default.stdout
    assert "already on base" in default.stdout
    assert "check: PASS" in default.stdout

    new_only = _cg(r, "check", "--base", "main", "--new-only")
    assert new_only.returncode == 0, new_only.stderr + new_only.stdout
    assert "already on base:" not in new_only.stdout

    all_gate = _cg(r, "check", "--base", "main", "--all")
    assert all_gate.returncode == 1, all_gate.stderr + all_gate.stdout
    assert "check: FAIL" in all_gate.stdout
    assert "already on base" in all_gate.stdout


def test_json_output_and_missing_db(shop, tmp_path):
    _edit(shop, "shop/util.py", "return 'pong'", "return 'pong!'")
    p = _cg(shop, "check", "--base", "main", "--json")
    assert p.returncode == 0, p.stderr + p.stdout
    data = json.loads(p.stdout)
    assert data["ok"] is True and data["status"] == "pass"
    assert data["counts"]["blocking"] == 0
    assert "findings" in data and "changed" in data
    miss = _cg(tmp_path, "check", "--db", str(tmp_path / "nope.db"))
    assert miss.returncode == 2
    both = _cg(shop, "check", "--base", "main", "--new-only", "--all")
    assert both.returncode == 2


def test_auto_detect_base(shop):
    _edit(shop, "shop/util.py", "return 'pong'", "return 'pong!'")
    p = _cg(shop, "check")
    assert p.returncode == 0, p.stderr + p.stdout
    assert "base main" in p.stdout


@pytest.fixture
def mcp():
    from cg_code_graph import mcp_server as M
    yield M
    importlib.reload(M)


def test_mcp_check_json_and_registry(mcp, shop, tmp_path, monkeypatch):
    _edit(shop, "shop/util.py", "return 'pong'", "return 'pong!'")
    mcp.configure(single_db=str(shop / "out/graph.db"))
    mcp.STATE["root"] = str(shop)
    text = mcp.check(base="main")
    assert "check: PASS" in text
    js = mcp.check(base="main", json=True)
    data = json.loads(js)
    assert data["ok"] is True and data["status"] == "pass"
    bad = mcp.check(base="main", new_only=True, all=True, json=True)
    err = json.loads(bad)
    assert err["ok"] is False and err["status"] == "error"

    other = _repo(tmp_path, "other")
    _edit(other, "shop/orders.py", "return 1", "return 11")
    reg = tmp_path / "registry.yaml"
    reg.write_text(
        "default: shop\nrepos:\n"
        f"  shop:\n    root: {shop}\n    db: {shop / 'out/graph.db'}\n"
        f"  other:\n    root: {other}\n    db: {other / 'out/graph.db'}\n",
        encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["cg-mcp", "--registry", str(reg)])
    monkeypatch.setattr(mcp.server, "run", lambda *a, **k: None)
    mcp.main(["--registry", str(reg)])
    tools = {t.name: t for t in asyncio.run(mcp.server.list_tools())}
    assert "check" in tools
    assert "repo" in (tools["check"].input_schema.get("properties") or {})
    shop_out = mcp.check(base="main", repo="shop")
    assert "check: PASS" in shop_out
    other_out = mcp.check(base="main", repo="other")
    assert "check: FAIL" in other_out
    unknown = mcp.check(base="main", repo="nope")
    assert "unknown repo" in unknown
