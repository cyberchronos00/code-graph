"""0.30.0 fixes from real-repo use of `cg verify` and `diff-impact --siblings`: ranked and capped siblings (busy tables
dropped), `--draft` resolving file:line refs / snake_case / UPPER_CASE / PascalCase names (exit 2 when nothing does), at
most 3 ranked tests per item, `test: ClassName` and `test: path/File.php`, artisan-command tests reaching the command,
`--strict`, unplanned changes without properties / constants / tests / migrations, compact `--md`, `--db` default."""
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

COMPOSER = '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}, "autoload-dev": {"psr-4": {"Tests\\\\": "tests/"}}}'

APP = {
    "composer.json": COMPOSER,
    "artisan": "",
    "config/stock.php": "<?php\nreturn ['batch_tracking' => env('STOCK_BATCH_TRACKING', false)];\n",
    "app/Console/Commands/LoadOpening.php": (
        "<?php\nnamespace App\\Console\\Commands;\n\nuse App\\Services\\FooLoader;\nuse Illuminate\\Console\\Command;\n\n"
        "class LoadOpening extends Command\n{\n    protected $signature = 'stock:load-opening {--dry}';\n\n"
        "    public function handle(FooLoader $loader): int\n    {\n        $loader->run();\n        return 0;\n    }\n}\n"),
    "app/Services/FooLoader.php": (
        "<?php\nnamespace App\\Services;\n\nuse Illuminate\\Support\\Facades\\DB;\n\nclass FooLoader\n{\n"
        "    public const BATCH_SIZE = 100;\n\n    public function run(): void\n    {\n"
        "        if (config('stock.batch_tracking')) {\n"
        "            DB::table('stock_batches')->insert(['batch_tracking' => 1]);\n        }\n    }\n}\n"),
    "app/Services/Other.php": "<?php\nnamespace App\\Services;\n\nclass Other\n{\n    public function noop(): int { return 1; }\n}\n",
    "tests/Feature/FooLoaderTest.php": (
        "<?php\nnamespace Tests\\Feature;\n\nuse Illuminate\\Support\\Facades\\Artisan;\nuse Tests\\TestCase;\n\n"
        "class FooLoaderTest extends TestCase\n{\n    public function test_loads(): void\n    {\n"
        "        $this->artisan('stock:load-opening --dry')->assertExitCode(0);\n    }\n\n"
        "    public function test_facade(): void\n    {\n        Artisan::call('stock:load-opening');\n"
        "        $this->assertTrue(true);\n    }\n}\n"),
    "tests/Unit/FooLoaderUnitTest.php": (
        "<?php\nnamespace Tests\\Unit;\n\nuse App\\Services\\FooLoader;\nuse Tests\\TestCase;\n\n"
        "class FooLoaderUnitTest extends TestCase\n{\n    public function test_run(): void\n    {\n"
        "        (new FooLoader())->run();\n        $this->assertTrue(true);\n    }\n}\n"),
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


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True, text=True, env=e)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path, APP)
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    return r, db, tmp_path


def _change(r):
    f = r / "app/Services/FooLoader.php"
    f.write_text(f.read_text().replace("'batch_tracking' => 1", "'batch_tracking' => 2")
                 .replace("public const BATCH_SIZE = 100;", "public const BATCH_SIZE = 200;\n    public int $seen = 0;"))
    (r / "database/migrations").mkdir(parents=True)
    (r / "database/migrations/2026_01_01_000000_add_x.php").write_text("<?php\nreturn new class { public function up(): void {} };\n")
    o = r / "app/Services/Other.php"
    o.write_text(o.read_text().replace("return 1;", "return 2;"))


# ------------------------------------------------------------------ 0. siblings ranked and capped

def _sib_repo(tmp_path):
    files = {"composer.json": COMPOSER, "artisan": "",
             "app/Base.php": ("<?php\nnamespace App;\nuse Illuminate\\Support\\Facades\\DB;\n\n"
                              "class Base { public function save() { return 0; } }\n"
                              "class A extends Base { public function save() { return DB::table('orders')->insert(['total' => 1]); } }\n"
                              "class B extends Base { public function save() { return 2; } }\n"
                              "class W { public function put() { return DB::table('orders')->insert(['total' => 3]); } }\n"
                              "class C { public function cur() { return DB::table('orders')->select('currency')->get(); } }\n")}
    # 12 readers of the column plus 5 table-only users: the table is busy (no sibling signal), the column is not
    files["app/Readers.php"] = "<?php\nnamespace App;\nuse Illuminate\\Support\\Facades\\DB;\n\n" + "".join(
        f"class R{i} {{ public function rows() {{ return DB::table('orders')->select('total')->get(); }} }}\n" for i in range(12)) + "".join(
        f"class T{i} {{ public function n() {{ return DB::table('orders')->count(); }} }}\n" for i in range(5))
    r = _repo(tmp_path, files)
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    f = r / "app/Base.php"
    f.write_text(f.read_text().replace("insert(['total' => 1])", "insert(['total' => 9])"))
    return r, db


def test_siblings_ranked_capped_and_busy_table_dropped(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r, db = _sib_repo(tmp_path)
    res = json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json", "--siblings", "--overlay").stdout)
    ids = [s["id"] for s in res["siblings"]]
    assert len(ids) == 10 and res["siblings_more"] == res["counts"]["siblings"] - 10 > 0
    assert ids[0] == "method:App\\B::save"                               # other implementation of the same method
    assert ids.index("method:App\\W::put") < ids.index("method:App\\R0::rows")   # writes the column > reads it
    every = [s["id"] for s in json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json", "--siblings", "--siblings-limit", "0").stdout)["siblings"]]
    assert not any(i.startswith("method:App\\T") for i in every)
    assert "method:App\\C::cur" not in [s["id"] for s in json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json",
                                                                          "--siblings", "--siblings-limit", "0").stdout)["siblings"]]
    text = _cg(r, "diff-impact", "HEAD", "--db", db, "--siblings", "--siblings-limit", "3").stdout
    assert "… " in text and "more (--siblings-limit 0 for all)" in text
    (r / ".cg.yaml").write_text("diff_impact:\n  siblings: true\n  siblings_limit: 2\n")
    assert len(json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json").stdout)["siblings"]) == 2
    (r / ".cg.yaml").write_text("diff_impact:\n  siblings_limit: -1\n")
    assert _cg(r, "diff-impact", "HEAD", "--db", db).returncode == 2


def test_verify_siblings_use_the_same_ranking_and_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r, db = _sib_repo(tmp_path)
    (tmp_path / "i.md").write_text("```cg-plan\nchange: A::save\n```\n")
    res = json.loads(_cg(r, "verify", "--issue", tmp_path / "i.md", "--db", db, "--json", "--siblings-limit", "2").stdout)
    assert [s["id"] for s in res["siblings"]][0] == "method:App\\B::save" and len(res["siblings"]) == 2
    assert res["siblings_more"] == res["siblings_total"] - 2 > 0


# ------------------------------------------------------------------ 1-2. --draft

def test_draft_resolves_refs_names_and_ranks_tests(app):
    r, db, tmp = app
    (tmp / "i.md").write_text("# Opening stock\n\nThe loader in app/Services/FooLoader.php:12-14 inserts when batch_tracking "
                              "is off. See LoadOpening, BATCH_SIZE and `Other::noop`.\n")
    p = _cg(r, "verify", "--issue", tmp / "i.md", "--db", db, "--draft")
    assert p.returncode == 0, p.stderr
    out = p.stdout
    assert "change: App\\Services\\FooLoader::run  # at app/Services/FooLoader.php:12-14" in out
    assert "change: App\\Console\\Commands\\LoadOpening" in out             # PascalCase class in prose
    assert "change: App\\Services\\FooLoader::BATCH_SIZE" in out           # UPPER_CASE constant
    assert "writes: stock_batches.batch_tracking" in out                    # snake_case column
    assert "change: App\\Services\\Other::noop" in out                      # backticked Class::method
    reach_run = [ln for ln in out.splitlines() if ln.startswith("test:") and ln.endswith("reaches Services\\FooLoader::run")]
    assert len(reach_run) <= 3
    assert reach_run[0].startswith("test: Tests\\Feature\\FooLoaderTest::")     # the test class named after the class


def test_draft_exits_2_when_nothing_resolves(app):
    r, db, tmp = app
    (tmp / "i.md").write_text("Something is off somewhere, please look.\n")
    p = _cg(r, "verify", "--issue", tmp / "i.md", "--db", db, "--draft")
    assert p.returncode == 2 and "nothing in the issue resolved" in p.stderr


# ------------------------------------------------------------------ 3-6. verify

def test_test_forms_artisan_strict_noise_and_compact_md(app):
    r, db, tmp = app
    _change(r)
    (tmp / "p.md").write_text("```cg-plan\nchange: FooLoader::run\ntest: FooLoaderTest\ntest: tests/Unit/FooLoaderUnitTest.php\n"
                              "scope: app/Services/FooLoader.php\n```\n")
    p = _cg(r, "verify", "--issue", tmp / "p.md", "--db", db, "--json")
    res = json.loads(p.stdout)
    st = {i["spec"]: i for i in res["items"]}
    assert st["FooLoaderTest"]["status"] == "done" and len(st["FooLoaderTest"]["tests"]) == 2
    assert st["tests/Unit/FooLoaderUnitTest.php"]["status"] == "done"
    # both artisan forms ($this->artisan, Artisan::call) reach FooLoader::run through the command's handle()
    assert {"Tests\\Feature\\FooLoaderTest::test_loads", "Tests\\Feature\\FooLoaderTest::test_facade"} <= set(st["FooLoader::run"]["tests"])
    # property, constant and migration are counted, not listed; the migration is never scope creep
    names = {u["name"] for u in res["unplanned"]}
    assert "$seen" not in names and "BATCH_SIZE" not in names and "up" not in names and "noop" in names
    assert res["unplanned_skipped"].get("migrations") and res["unplanned_skipped"].get("properties")
    assert res["scope_creep"] == 1 and p.returncode == 1           # Other::noop is outside the scope
    allc = json.loads(_cg(r, "verify", "--issue", tmp / "p.md", "--db", db, "--json", "--all-changes").stdout)
    assert "up" in {u["name"] for u in allc["unplanned"]} and allc["scope_creep"] == 1
    md = _cg(r, "verify", "--issue", tmp / "p.md", "--db", db, "--md").stdout
    assert "not listed:" in md and "--all-changes" in md


def test_strict_and_compact_tests_column(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {"composer.json": COMPOSER, "artisan": "",
             "app/S.php": "<?php\nnamespace App;\nclass S { public function a() { return 1; } public function b() { return 2; } }\n"}
    for i in range(5):
        files[f"tests/Unit/S{i}Test.php"] = (f"<?php\nnamespace Tests\\Unit;\nuse App\\S;\nclass S{i}Test extends \\Tests\\TestCase {{\n"
                                             f"    public function test_a(): void {{ (new S())->a(); }}\n}}\n")
    r = _repo(tmp_path, files)
    db = tmp_path / "g.db"
    index_project(r, db, "r")
    f = r / "app/S.php"
    f.write_text(f.read_text().replace("return 1;", "return 3;").replace("return 2;", "return 4;"))
    (tmp_path / "p.md").write_text("```cg-plan\nchange: S::a\nchange: S::b\n```\n")
    assert _cg(r, "verify", "--issue", tmp_path / "p.md", "--db", db).returncode == 0     # untested is not a failure ...
    assert _cg(r, "verify", "--issue", tmp_path / "p.md", "--db", db, "--strict").returncode == 1   # ... unless --strict
    md = _cg(r, "verify", "--issue", tmp_path / "p.md", "--db", db, "--md").stdout
    row = next(ln for ln in md.splitlines() if "`change: S::a`" in ln)
    assert "| 5: " in row and row.count("::test_a") == 3
    full = _cg(r, "verify", "--issue", tmp_path / "p.md", "--db", db, "--md", "--full").stdout
    assert next(ln for ln in full.splitlines() if "`change: S::a`" in ln).count("::test_a") == 5


def test_db_defaults_to_out_graph_db(app):
    r, db, tmp = app
    (r / "out").mkdir()
    shutil.copy(db, r / "out/graph.db")
    (tmp / "p.md").write_text("```cg-plan\nchange: FooLoader::run\n```\n")
    p = _cg(r, "verify", "--issue", tmp / "p.md", "--json")
    assert p.returncode in (0, 1), p.stderr
    assert json.loads(p.stdout)["items"][0]["spec"] == "FooLoader::run"
