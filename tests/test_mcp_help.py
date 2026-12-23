"""0.32.0: a self-explaining MCP: every tool says when to use it and gives an example call; wrong / missing arguments,
unknown tools and unknown symbols get a hint with the right call and close candidates; guessed argument names are
accepted; `how` maps a plain question to a tool; the read tools take the PR overlay; MCP diff_impact and verify options."""
import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.how import how
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
needs = [pytest.mark.skipif(not shutil.which("git"), reason="git not installed"),
         pytest.mark.skipif(not shutil.which("php"), reason="php not installed")]

COMPOSER = '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}'
H = "<?php\nnamespace App\\Services;\nuse Illuminate\\Support\\Facades\\DB;\n\n"
FILES = {
    "composer.json": COMPOSER, "artisan": "",
    "app/Services/OrderService.php": H + "class OrderService\n{\n    public function place(int $id)\n    {\n"
                                         "        return DB::table('orders')->insert(['status' => 'new']);\n    }\n}\n",
    "app/Services/Checkout.php": H + "class Checkout\n{\n    public function run(OrderService $s)\n    {\n        return $s->place(1);\n    }\n}\n",
}

PHRASES = {   # question -> the tool the first suggestion must name
    "who calls OrderService::place?": "callers",
    "where is useEmployees used": "callers",
    "what breaks if I change PriceCalculator::total": "impact",
    "who writes orders.status": "writers",
    "which code updates the column orders.total": "writers",
    "who reads users.email": "readers",
    "where is the TAX_RATE constant read": "readers",
    "where is the env key APP_LOCALE read": "readers",
    "what tests cover RefundService::refund": "tests_covering",
    "does StockLoader have tests": "tests_covering",
    "what does this PR affect": "diff_impact",
    "review my branch": "diff_impact",
    "which code paths are parallel to DailyReport::currency": "siblings",
    "which routes have no auth guard": "routes",
    "which frontend components call the orders API": "api_calls",
    "is there already a component like an employee avatar chip": "reuse",
    "do we have a helper that formats money already": "reuse",
    "check the plan for issue #177": "verify",
    "show me the source of OrderService::place": "snippet",
    "where is OrderService defined": "search",
    "what does page:/orders end up reading": "downstream",
    "how does page:/reports reach orders.total": "path",
    "where is currency resolved differently": "resolutions",
    "what depends on the table orders": "reaches",
    "how does the refund flow work": "explore",
    "onboard me to this unfamiliar repository": "onboard",
    "what shared primitives does this repo already have": "primitives",
    "will these branches conflict": "overlap",
    "what is the merge order for parallel branches": "overlap",
}


@pytest.mark.parametrize("q,tool", list(PHRASES.items()))
def test_how_maps_phrasings(q, tool):
    res = how(q)
    assert res["suggestions"] and res["suggestions"][0]["tool"] == tool, (q, res["suggestions"])
    assert 1 <= len(res["suggestions"]) <= 3


def test_how_fills_the_subject_and_cli():
    s = how("who writes orders.status")["suggestions"][0]
    assert s["call"] == 'writers(table="orders.status")' and s["cli"].startswith("cg writers orders.status")
    assert how("check the plan for issue #177")["suggestions"][0]["call"] == 'verify(issue="177")'
    assert how("how does page:/reports reach orders.total")["suggestions"][0]["call"] == \
        'path(source="page:/reports", target="orders.total")'


def test_how_cli():
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    p = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "how", "who", "calls", "Foo::bar"], capture_output=True, text=True, env=e)
    assert p.returncode == 0 and 'callers(symbol="Foo::bar")' in p.stdout and "cli: cg impact Foo::bar" in p.stdout
    p = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "how", "who writes orders.status", "--json"], capture_output=True, text=True, env=e)
    assert '"tool": "writers"' in p.stdout
    assert subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "how"], capture_output=True, text=True, env=e).returncode == 2


def test_every_tool_says_when_and_gives_an_example():
    from cg_code_graph import mcp_server as M
    tools = asyncio.run(M.server.list_tools())
    for t in tools:
        d = t.description or ""
        assert d.startswith("Use "), (t.name, d[:60])
        assert f"Example: {t.name}(" in d, t.name


@pytest.fixture
def mcp(tmp_path, monkeypatch):
    if not (shutil.which("git") and shutil.which("php")):
        pytest.skip("git and php needed")
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("CG_OVERLAY", raising=False)
    r = tmp_path / "r"
    for rel, body in FILES.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    g = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    subprocess.run(g + ["add", "."], check=True)
    subprocess.run(g + ["commit", "-qm", "A"], check=True)
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    from cg_code_graph import mcp_server as M
    old = dict(M.STATE)
    M.STATE.update(db=str(db), root=str(r))
    yield M, r
    M.STATE.clear()
    M.STATE.update(old)


def _call(M, name, args):
    res = asyncio.run(M.server.call_tool(name, args))
    return res.content[0].text, res.structured_content


def test_aliases_and_coercion(mcp):
    M, _ = mcp
    txt, _ = _call(M, "node", {"symbol": "OrderService::place"})
    assert "method:App\\Services\\OrderService::place" in txt
    txt, _ = _call(M, "snippet", {"name": "OrderService::place"})
    assert "insert(" in txt
    txt, _ = _call(M, "reaches", {"targets": "orders.status"})        # a string where a list is expected
    assert "Checkout::run" in txt or "OrderService::place" in txt
    txt, _ = _call(M, "impact", {"method": "OrderService::place", "max_items": "5"})
    assert "transitive callers: 1" in txt
    txt, _ = _call(M, "callers", {"method": "OrderService::place", "limit": "5"})
    assert "Checkout::run" in txt
    txt, _ = _call(M, "tests_covering", {"symbol": "OrderService::place"})
    assert "the arguments do not fit" not in txt


def test_bad_arguments_get_a_hint(mcp):
    M, _ = mcp
    txt, _ = _call(M, "path", {"source": "page:/x"})
    assert "missing: `target`" in txt and "call it as: path(source, target" in txt and 'Example: ' not in txt
    assert 'example: path(source="page:/reports", target="orders.total")' in txt
    txt, _ = _call(M, "impact", {"method": "OrderService::place", "max_items": "lots"})
    assert "`max_items`: Input should be a valid integer" in txt
    txt, _ = _call(M, "search", {"nmae": "Order"})
    assert "unknown argument `nmae` (did you mean `name`?)" in txt
    txt, _ = _call(M, "who_calls", {"symbol": "X"})
    assert "unknown tool `who_calls`" in txt and "callers" in txt and "how(question" in txt


def test_unknown_symbol_lists_close_matches(mcp):
    M, _ = mcp
    txt, _ = _call(M, "impact", {"method": "OrderServce::place"})
    assert "close matches:" in txt and "OrderService::place" in txt.split("close matches:", 1)[1]
    txt, _ = _call(M, "node", {"id_or_symbol": "Chekout"})
    assert "close matches:" in txt and "class:App\\Services\\Checkout" in txt


def test_read_tools_take_the_overlay(mcp, monkeypatch):
    M, r = mcp
    monkeypatch.setenv("CG_NO_AUTO_REFRESH", "1")   # the base graph must stay as indexed here
    (r / "app/Services/Refund.php").write_text(H + "class Refund\n{\n    public function issue(OrderService $s)\n    {\n"
                                                   "        return $s->place(2);\n    }\n}\n")
    txt, sc = _call(M, "search", {"name": "Refund"})
    assert "Refund::issue" not in txt
    txt, sc = _call(M, "search", {"name": "Refund", "overlay": True})
    assert "Refund::issue" in txt and sc["overlay"]["used"] is True and "freshness" in sc
    txt, _ = _call(M, "impact", {"method": "OrderService::place", "overlay": True})
    assert "transitive callers: 2" in txt
    txt, _ = _call(M, "callers", {"symbol": "OrderService::place", "overlay": True})
    assert "Refund::issue" in txt
    txt, _ = _call(M, "node", {"id_or_symbol": "Refund::issue", "overlay": True})
    assert "app/Services/Refund.php" in txt
    monkeypatch.setenv("CG_OVERLAY", "1")
    txt, _ = _call(M, "callers", {"symbol": "OrderService::place"})
    assert "Refund::issue" in txt


def test_mcp_diff_impact_and_verify_options(mcp, tmp_path):
    M, r = mcp
    p = r / "app/Services/OrderService.php"
    p.write_text(p.read_text().replace("'new'", "'open'"))
    txt, _ = _call(M, "diff_impact", {"base": "HEAD"})
    assert "OrderService.php:7  place" in txt and "Checkout.php:9  run" in txt
    plan = tmp_path / "plan.md"
    plan.write_text("```cg-plan\nchange: OrderService::place\n```\n")
    txt, _ = _call(M, "verify", {"issue": str(plan), "strict": True, "siblings_limit": 0})
    assert "Plan check" in txt and "untested" in txt
