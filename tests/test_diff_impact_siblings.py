"""`cg diff-impact --siblings`: sibling code paths the diff did not change."""
import json
import shutil
import subprocess
import sys

import pytest

from cg_code_graph.indexer import index_project

pytestmark = [pytest.mark.skipif(not shutil.which("git"), reason="git not installed"),
              pytest.mark.skipif(not shutil.which("php"), reason="php not installed")]

PHP = {
    "composer.json": '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}\n',
    "artisan": "",
    "app/Batch.php": ("<?php\nnamespace App;\n\ninterface Opens { public function isOpen(): bool; }\n\n"
                      "class Batch { public function isOpen(): bool { return true; } }\n\n"
                      "class Stock extends Batch { public function isOpen(): bool { return true; } }\n\n"
                      "class Transfer extends Batch { public function isOpen(): bool { return true; } }\n\n"
                      "class Ledger implements Opens { public function isOpen(): bool { return false; } }\n"),
    "app/Report.php": ("<?php\nnamespace App;\nuse Illuminate\\Support\\Facades\\DB;\n\n"
                       "class DailyReport {\n    public function totals() { return DB::table('orders')->sum('total'); }\n}\n"
                       "class MonthlyReport {\n    public function totals() { return DB::table('orders')->sum('total'); }\n}\n"
                       "class AuditReport {\n    public function rows() { return DB::table('orders')->select('currency')->get(); }\n}\n"),
}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout


def _cli(repo, db, *args):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "diff-impact", *args, "--db", str(db)],
                          cwd=repo, capture_output=True, text=True)


@pytest.fixture
def php(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = tmp_path / "r"
    for rel, body in PHP.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    b = r / "app/Batch.php"
    b.write_text(b.read_text().replace("class Stock extends Batch { public function isOpen(): bool { return true; } }",
                                       "class Stock extends Batch { public function isOpen(): bool { return false; } }"))
    p = r / "app/Report.php"
    p.write_text(p.read_text().replace("class DailyReport {\n    public function totals() { return DB::table('orders')->sum('total'); }",
                                       "class DailyReport {\n    public function totals() { return DB::table('orders')->sum('total') + 0; }"))
    return r, db


def _sibs(proc):
    assert proc.returncode == 0, proc.stderr
    return {s["id"]: s for s in json.loads(proc.stdout)["siblings"]}


def test_siblings_off_by_default(php):
    r, db = php
    res = json.loads(_cli(r, db, "HEAD", "--json").stdout)
    assert "siblings" not in res
    assert "Siblings not changed" not in _cli(r, db, "HEAD").stdout


def test_siblings_hierarchy_overrides_and_parallel_tables(php):
    r, db = php
    sibs = _sibs(_cli(r, db, "HEAD", "--json", "--siblings", "--overlay"))
    t = sibs["method:App\\Transfer::isOpen"]
    assert "Stock::isOpen" in t["of"]
    assert any(w.startswith("same method in a sibling class") for w in t["why"])
    m = sibs["method:App\\MonthlyReport::totals"]
    assert m["of"] == ["DailyReport::totals"] and any("column orders.total" in w for w in m["why"])
    assert m["name"] == "MonthlyReport::totals" and m["file"] == "app/Report.php"
    a = sibs["method:App\\AuditReport::rows"]
    assert any("table orders" in w for w in a["why"])
    # nothing the diff changed is listed as a sibling
    assert "method:App\\Stock::isOpen" not in sibs and "method:App\\DailyReport::totals" not in sibs
    assert not any(s.get("stale") for s in sibs.values())


def test_siblings_text_and_stale_without_overlay(php):
    r, db = php
    out = _cli(r, db, "HEAD", "--siblings").stdout
    assert "Siblings not changed (" in out
    line = next(x for x in out.splitlines() if "Transfer::isOpen" in x and "sibling of" in x)
    assert "sibling of" in line and "stale: re-read" in line     # its file changed after the graph; no overlay
    sibs = _sibs(_cli(r, db, "HEAD", "--json", "--siblings"))
    assert sibs["method:App\\Transfer::isOpen"]["stale"] is True


def test_config_turns_siblings_on_and_flag_off(php):
    r, db = php
    (r / ".cg.yaml").write_text("diff_impact:\n  siblings: true\n")
    assert "siblings" in json.loads(_cli(r, db, "HEAD", "--json").stdout)
    assert "siblings" not in json.loads(_cli(r, db, "HEAD", "--json", "--no-siblings").stdout)
    (r / ".cg.yaml").write_text("diff_impact:\n  siblings: yes please\n")
    proc = _cli(r, db, "HEAD", "--json")
    assert proc.returncode == 2 and "diff_impact.siblings" in proc.stderr
