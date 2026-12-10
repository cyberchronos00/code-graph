"""The PR overlay on a linked graph (several repos): the member whose checkout is --root (or the cwd) is overlaid and
linked again with the other members, so new files in it are new in the PR, verify finds them, and client calls in new
code reach the other member's routes."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.extractors import status as extractor_status
from cg_code_graph.indexer import index_project
from cg_code_graph.link import link_many

ROOT = Path(__file__).resolve().parents[1]
pytestmark = [pytest.mark.skipif(not shutil.which("git"), reason="git not installed"),
              pytest.mark.skipif(not shutil.which("php"), reason="php not installed"),
              pytest.mark.skipif(not (shutil.which("node") and extractor_status("typescript")["installed"]),
                                 reason="node + the TypeScript extractor are needed")]

BACK = {
    "composer.json": '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}',
    "artisan": "",
    "routes/api.php": "<?php\nuse App\\Http\\Controllers\\OrderController;\nuse Illuminate\\Support\\Facades\\Route;\n\n"
                      "Route::get('/orders', [OrderController::class, 'index']);\n",
    "app/Http/Controllers/OrderController.php": "<?php\nnamespace App\\Http\\Controllers;\n\nclass OrderController\n{\n"
                                                "    public function index() { return []; }\n}\n",
}
FRONT = {
    "package.json": '{"name": "front", "private": true, "dependencies": {"nuxt": "^3.12.0", "vue": "^3.4.0"}}',
    "tsconfig.json": '{"extends": "./.nuxt/tsconfig.json"}',
    "nuxt.config.ts": "export default defineNuxtConfig({})\n",
    ".gitignore": "out/\n",
    "composables/useOrders.ts": "export function useOrders() {\n  return $fetch('/api/orders')\n}\n",
}


def _repo(base: Path, name: str, files: dict) -> Path:
    r = base / name
    for rel, body in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    g = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    subprocess.run(g + ["add", "."], check=True)
    subprocess.run(g + ["commit", "-qm", "A"], check=True)
    return r


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True, text=True, env=e)


@pytest.fixture
def linked(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    back = _repo(tmp_path, "back", BACK)
    front = _repo(tmp_path, "front", FRONT)
    (front / "out").mkdir()
    index_project(back, tmp_path / "back.db", "back")
    index_project(front, front / "out/front.db", "front")
    link_many([("back", str(tmp_path / "back.db"), "backend"), ("front", str(front / "out/front.db"), "frontend")],
              str(front / "out/graph.db"))
    (front / "composables/useRefunds.ts").write_text("/** Refunds of an order. */\nexport function useRefunds() {\n"
                                                     "  return $fetch('/api/orders')\n}\n")
    return front, back, tmp_path


def test_diff_impact_overlays_the_member(linked):
    front, _, _ = linked
    p = _cg(front, "diff-impact", "HEAD", "--db", "out/graph.db", "--overlay", "--json", "--no-tests")
    assert "overlay failed" not in p.stderr and "in front, re-linked with 1 other member" in p.stderr
    res = json.loads(p.stdout)
    new = [c for c in res["changed"] if c.get("new_in_pr")]
    assert any(c["name"].startswith("useRefunds") for c in new), res["changed"]


def test_verify_finds_the_new_file(linked):
    front, _, tmp = linked
    (tmp / "plan.md").write_text("```cg-plan\nadd: useRefunds\n```\n")
    p = _cg(front, "verify", "--issue", tmp / "plan.md", "--db", "out/graph.db", "--json")
    res = json.loads(p.stdout)
    assert "overlay failed" not in p.stderr
    assert res["items"][0]["status"] in ("done", "untested"), res["items"]


def test_read_commands_and_cross_repo_edges(linked):
    front, back, _ = linked
    assert "useRefunds" in _cg(front, "search", "useRefunds", "--db", "out/graph.db", "--overlay").stdout
    out = _cg(front, "downstream", "useRefunds", "--db", "out/graph.db", "--overlay").stdout
    assert "OrderController::index" in out or "/orders" in out, out
    # --root names the member when run elsewhere; a checkout that is no member is refused with the member list
    assert "useRefunds" in _cg(back, "search", "useRefunds", "--db", front / "out/graph.db", "--overlay", "--root", front).stdout
    other = _repo(front.parent, "other", {"x.txt": "x"})
    p = _cg(other, "search", "useRefunds", "--db", front / "out/graph.db", "--overlay")
    assert "is no member of this linked graph" in p.stderr


def test_mcp_read_tools_overlay_the_member(linked):
    import asyncio
    from cg_code_graph import mcp_server as M
    front, _, _ = linked
    old = dict(M.STATE)
    try:
        M.STATE.update(db=str(front / "out/graph.db"), root=str(front))
        r = asyncio.run(M.server.call_tool("search", {"name": "useRefunds", "overlay": True}))
        assert "useRefunds" in r.content[0].text and r.structured_content["overlay"]["used"] is True
    finally:
        M.STATE.clear()
        M.STATE.update(old)
