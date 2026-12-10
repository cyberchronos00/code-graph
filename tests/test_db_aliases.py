"""`.cg.yaml` graph DB aliases: `dbs:` (alias -> path, relative to the repo, `~` / `$VAR` expanded), `--db ALIAS`
everywhere, `default_db` for commands without `--db`, a hint when a miss is found under another alias, MCP `db=`
and `graphs`, and `cg config show` listing the aliases."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
pytestmark = [pytest.mark.skipif(not shutil.which("git"), reason="git not installed"),
              pytest.mark.skipif(not shutil.which("php"), reason="php not installed")]
COMPOSER = '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}'


def _repo(base: Path, name: str, cls: str) -> Path:
    r = base / name
    (r / "app").mkdir(parents=True)
    (r / "composer.json").write_text(COMPOSER)
    (r / "artisan").write_text("")
    (r / f"app/{cls}.php").write_text(f"<?php\nnamespace App;\n\nclass {cls}\n{{\n    public function go() {{ return 1; }}\n}}\n")
    g = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    subprocess.run(g + ["add", "."], check=True)
    subprocess.run(g + ["commit", "-qm", "A"], check=True)
    return r


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    front = _repo(tmp_path, "front", "Panel")
    back = _repo(tmp_path, "back", "Ledger")
    (front / "out").mkdir()
    index_project(front, front / "out/graph.db", "front")
    (tmp_path / "fetched").mkdir()
    index_project(back, tmp_path / "fetched/api.db", "back")
    monkeypatch.setenv("CG_TEST_FETCHED", str(tmp_path / "fetched"))
    (front / ".cg.yaml").write_text("dbs:\n  front: out/graph.db\n  api: $CG_TEST_FETCHED/api.db\n"
                                    "  linked: out/front+back.db\ndefault_db: front\n")
    return front, tmp_path


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True, text=True, env=e)


def test_alias_default_and_hint(two):
    front, _ = two
    assert "class:App\\Panel" in _cg(front, "search", "Panel").stdout                 # default_db
    assert "class:App\\Ledger" in _cg(front, "search", "Ledger", "--db", "api").stdout   # --db ALIAS
    assert "class:App\\Ledger" in _cg(front, "search", "Ledger", "--db=api").stdout
    out = _cg(front, "impact", "Ledger::go").stdout
    assert "hint: 'Ledger::go' is not in front; found in api (use --db api)" in out
    out = _cg(front, "snippet", "Ledger::go").stdout
    assert "found in api (use --db api)" in out
    assert "hint:" not in _cg(front, "search", "Nothing").stdout
    assert "return 1" in _cg(front / "app", "snippet", "Ledger::go", "--db", "api").stdout    # from a subdirectory


def test_alias_for_verify_and_diff_impact(two, tmp_path):
    front, _ = two
    (front / "app/Panel.php").write_text((front / "app/Panel.php").read_text().replace("return 1", "return 2"))
    res = json.loads(_cg(front, "diff-impact", "HEAD", "--db", "front", "--json").stdout)
    assert any(c["id"] == "method:App\\Panel::go" for c in res["changed"])
    (tmp_path / "p.md").write_text("```cg-plan\nchange: Panel::go\n```\n")
    out = _cg(front, "verify", "--issue", tmp_path / "p.md", "--md").stdout       # default_db, no --db
    assert "Plan check" in out and "Panel::go" in out


def test_config_show_and_validation(two):
    front, _ = two
    out = _cg(front, "config", "show", ".").stdout
    assert "dbs.front" in out and "default_db, exists: " in out and "dbs.linked" in out and "missing: " in out
    (front / ".cg.yaml").write_text("dbs:\n  front: out/graph.db\ndefault_db: nope\n")
    p = _cg(front, "config", "validate", ".")
    assert p.returncode != 0 and "default_db" in (p.stdout + p.stderr)
    (front / ".cg.yaml").write_text("dbs: [out/graph.db]\n")
    assert _cg(front, "config", "validate", ".").returncode != 0


def test_mcp_db_argument_hint_and_graphs(two):
    front, _ = two
    from cg_code_graph import mcp_server as M
    old = dict(M.STATE)
    try:
        M.STATE.update(db=str(front / "out/graph.db"), root=str(front))
        call = lambda n, a: asyncio.run(M.server.call_tool(n, a))
        r = call("search", {"name": "Ledger", "db": "api"})
        assert "class:App\\Ledger" in r.content[0].text
        r = call("impact", {"method": "Ledger::go"})
        assert "found in api (use db=\"api\")" in r.content[0].text
        assert r.structured_content["hint"].startswith("hint: 'Ledger::go' is not in front")
        r = call("node", {"id_or_symbol": "X", "db": "nope"})
        assert "unknown db 'nope'" in r.content[0].text and "linked (missing)" in r.content[0].text
        txt = call("graphs", {}).content[0].text
        assert "api:" in txt and "front:" in txt and "<- serving" in txt
    finally:
        M.STATE.clear()
        M.STATE.update(old)


def test_mcp_server_starts_on_default_db(two):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    front, _ = two
    (front / ".cg.yaml").write_text((front / ".cg.yaml").read_text().replace("default_db: front", "default_db: api"))

    async def go():
        env = {**os.environ, "PYTHONPATH": str(ROOT), "HOME": str(front.parent)}
        params = StdioServerParameters(command=sys.executable, cwd=str(front), env=env,
                                       args=["-m", "cg_code_graph.mcp_server", "--root", str(front)])
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.call_tool("search", {"name": "Ledger"})
                return res.content[0].text
    assert "class:App\\Ledger" in asyncio.run(go())
