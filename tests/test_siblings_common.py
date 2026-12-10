"""Siblings drop what is too common to mean anything: a framework / vendor base class or one with more than 15
children, a column more than 15 methods access (ids, tenant keys, timestamps) unless both write it and few do; a
shared trait ranks low; the header shows `shown of total`. And `cg impact --overlay` finds symbols new in the PR."""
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
H = "<?php\nnamespace App;\nuse Illuminate\\Support\\Facades\\DB;\n\n"


def _files():
    f = {"composer.json": COMPOSER, "artisan": ""}
    # a busy project base (17 children) and a small one (3 children), all with index()
    f["app/Busy.php"] = H + "abstract class BusyBase {}\n" + "".join(
        f"class Busy{i} extends BusyBase {{ public function index() {{ return {i}; }} }}\n" for i in range(17))
    f["app/Small.php"] = H + "abstract class SmallBase {}\n" + "".join(
        f"class Small{i} extends SmallBase {{ public function index() {{ return {i}; }} }}\n" for i in range(3))
    # a framework base outside the project
    f["app/Cmds.php"] = H + "".join(
        f"class Cmd{i} extends \\Illuminate\\Console\\Command {{ public function handle() {{ return {i}; }} }}\n" for i in range(3))
    # a trait shared by two classes
    f["app/Scoped.php"] = H + "trait Scoped {}\nclass Ta { use Scoped; public function show() { return 1; } }\n" \
                              "class Tb { use Scoped; public function show() { return 2; } }\n"
    # a tenant key 20 methods read; a ledger column two methods write
    f["app/Tenant.php"] = H + "".join(
        f"class Q{i} {{ public function rows($t) {{ return DB::table('tenants')->where('id', $t)->get(); }} }}\n" for i in range(20)) + \
        "class P { public function go($t) { DB::table('tenants')->where('id', $t)->first();\n" \
        "    return DB::table('ledger')->insert(['amount' => 1]); } }\n" \
        "class L { public function post() { return DB::table('ledger')->insert(['amount' => 2]); } }\n"
    return f


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True, text=True, env=e)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = tmp_path / "r"
    for rel, body in _files().items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    return r, db


def _edit(r, rel, old, new):
    p = r / rel
    p.write_text(p.read_text().replace(old, new, 1))


def _sibs(r, db, *extra):
    res = json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json", "--siblings", "--overlay", "--siblings-limit", "0", *extra).stdout)
    return {s["id"]: s for s in res["siblings"]}, res


def test_busy_and_framework_bases_make_no_siblings(repo):
    r, db = repo
    _edit(r, "app/Busy.php", "return 0;", "return 100;")
    _edit(r, "app/Small.php", "return 0;", "return 100;")
    _edit(r, "app/Cmds.php", "return 0;", "return 100;")
    sib, _ = _sibs(r, db)
    assert "method:App\\Small1::index" in sib and "method:App\\Small2::index" in sib
    assert sib["method:App\\Small1::index"]["rank"] == 4
    assert not any(i.startswith("method:App\\Busy") for i in sib)       # 17 children: too common
    assert not any(i.startswith("method:App\\Cmd") for i in sib)        # a framework base


def test_shared_trait_ranks_low(repo):
    r, db = repo
    _edit(r, "app/Scoped.php", "return 1;", "return 10;")
    sib, _ = _sibs(r, db)
    assert sib["method:App\\Tb::show"]["rank"] == 2


def test_busy_column_dropped_unless_few_write_it(repo):
    r, db = repo
    _edit(r, "app/Tenant.php", "['amount' => 1]", "['amount' => 5]")
    sib, _ = _sibs(r, db)
    assert "method:App\\L::post" in sib and "writes the same" in sib["method:App\\L::post"]["why"][0]
    assert not any(i.startswith("method:App\\Q") for i in sib)          # 21 methods read tenants.id


def test_header_shows_shown_of_total(repo):
    r, db = repo
    _edit(r, "app/Small.php", "return 0;", "return 100;")
    _edit(r, "app/Scoped.php", "return 1;", "return 10;")
    _edit(r, "app/Tenant.php", "['amount' => 1]", "['amount' => 5]")
    _, res = _sibs(r, db)
    total = res["counts"]["siblings"]
    assert total >= 3
    out = _cg(r, "diff-impact", "HEAD", "--db", db, "--siblings", "--overlay", "--siblings-limit", "2").stdout
    assert f"Siblings not changed (2 of {total})" in out
    out = _cg(r, "diff-impact", "HEAD", "--db", db, "--siblings", "--overlay", "--siblings-limit", "0").stdout
    assert f"Siblings not changed ({total})" in out


def test_impact_overlay_finds_symbols_new_in_the_pr(repo, tmp_path):
    r, db = repo
    (r / "app/Fresh.php").write_text(H + "class Fresh { public function run() { return 1; } }\n"
                                         "class User1 { public function go(Fresh $f) { return $f->run(); } }\n")
    assert "no method matches" in _cg(r, "impact", "Fresh::run", "--db", db).stdout
    for spec in ("Fresh::run", "App\\Fresh::run", "Fresh"):
        out = _cg(r, "impact", spec, "--db", db, "--overlay").stdout
        assert "Fresh::run" in out and "User1::go" in out, (spec, out)
    # from outside the checkout, with --root
    out = _cg(tmp_path, "impact", "Fresh::run", "--db", db, "--overlay", "--root", r).stdout
    assert "User1::go" in out
    # an overlay that cannot be built says so
    shutil.rmtree(r / ".git")
    out = _cg(r, "impact", "Fresh::run", "--db", db, "--overlay").stdout
    assert "the overlay failed" in out
