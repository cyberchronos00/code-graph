"""`cg diff-impact --phpunit`: one ready-to-run PHP test command for the affected tests."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph import diff_impact as DI
from cg_code_graph.indexer import index_project

pytestmark = pytest.mark.skipif(not shutil.which("git") or not shutil.which("php"),
                                reason="needs git and php (the fixture is a Laravel-like PHP project)")

FILES = {
    "composer.json": '{"name": "fixture/app", "require": {"laravel/framework": "^11.0"}, '
                     '"autoload": {"psr-4": {"App\\\\": "app/"}}}',
    "artisan": "#!/usr/bin/env php\n<?php\n",
    "app/Calc.php": "<?php\nnamespace App;\nclass Calc {\n    public function add(int $a, int $b): int { return $a + $b; }\n"
                    "    public function mul(int $a, int $b): int { return $a * $b; }\n}\n",
    "tests/Feature/CalcTest.php": "<?php\nnamespace Tests\\Feature;\nuse App\\Calc;\nuse PHPUnit\\Framework\\TestCase;\n"
                                  "class CalcTest extends TestCase {\n"
                                  "    public function test_add(): void { $this->assertSame(3, (new Calc())->add(1, 2)); }\n"
                                  "    public function test_add_again(): void { $this->assertSame(5, (new Calc())->add(2, 3)); }\n"
                                  "}\n",
    "tests/Unit/OtherTest.php": "<?php\nnamespace Tests\\Unit;\nuse PHPUnit\\Framework\\TestCase;\n"
                                "class OtherTest extends TestCase {\n"
                                "    public function test_nothing(): void { $this->assertTrue(true); }\n}\n",
}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                           "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, check=True).stdout.strip()


def _fixture(tmp_path, artisan=True):
    repo = tmp_path / ("laravel" if artisan else "plain")
    for rel, body in FILES.items():
        if rel == "artisan" and not artisan:
            continue
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    db = tmp_path / f"{repo.name}.db"
    index_project(repo, db, repo.name)
    (repo / "app/Calc.php").write_text(FILES["app/Calc.php"].replace("return $a + $b;", "return $b + $a;"))
    _git(repo, "commit", "-qam", "change")
    return repo, db


def _cli(repo, db, *args, base="HEAD~1"):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "diff-impact", base, *args, "--db", str(db)],
                          cwd=repo, capture_output=True, text=True)


def test_artisan_filter(tmp_path):
    repo, db = _fixture(tmp_path)
    proc = _cli(repo, db, "--phpunit")
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[-2] == "phpunit"
    assert lines[-1] == r"  php artisan test --filter '(^Tests\\Feature\\CalcTest::test_add\b|^Tests\\Feature\\CalcTest::test_add_again\b)'"
    res = json.loads(_cli(repo, db, "--phpunit", "--json").stdout)
    assert res["phpunit_command"] == lines[-1].strip()
    assert all("_ids" not in t for t in res["tests"])


def test_no_artisan_uses_vendor_bin(tmp_path):
    repo, db = _fixture(tmp_path, artisan=False)
    proc = _cli(repo, db, "--phpunit", "--no-tests")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == r"vendor/bin/phpunit --filter '(^Tests\\Feature\\CalcTest::test_add\b|^Tests\\Feature\\CalcTest::test_add_again\b)'" + "\n"


def test_no_php_tests(tmp_path):
    repo, db = _fixture(tmp_path)
    (repo / "app/Calc.php").write_text((repo / "app/Calc.php").read_text().replace("$a * $b", "$b * $a"))
    proc = _cli(repo, db, "--phpunit", "--no-tests", base="HEAD")     # only mul() changed: no test reaches it
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "(no PHP tests affected)\n"


def test_class_only_and_long_filter(tmp_path):
    assert DI.phpunit_line(tmp_path, [{"file": "tests/Unit/BarTest.php", "cases": []}]) == \
        r"vendor/bin/phpunit --filter '(^|\\)BarTest::'"
    many = [{"file": f"tests/Feature/T{i}Test.php",
             "cases": [{"id": f"test:Tests\\Feature\\T{i}Test::test_case_with_a_long_name_{j}"} for j in range(20)]}
            for i in range(30)]
    line = DI.phpunit_line(tmp_path, many)
    assert "--filter" not in line and line.startswith("vendor/bin/phpunit tests/Feature/T0Test.php ")
    assert line.split()[-1] == "tests/Feature/T9Test.php"
    assert DI.phpunit_line(tmp_path, [{"file": "tests/test_py.py", "cases": []}]) == DI.NO_PHP_TESTS


def test_without_flag_unchanged(tmp_path):
    repo, db = _fixture(tmp_path)
    proc = _cli(repo, db)
    assert "\nphpunit\n" not in proc.stdout
    assert "phpunit_command" not in json.loads(_cli(repo, db, "--json").stdout)
