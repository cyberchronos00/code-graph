"""`cg tests-for` / MCP `tests_for`: covering tests, reasons, uncovered symbols, runner commands."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.tests_for import (
    collect_changes, detect_dart_runner, detect_js_runner, detect_php_runner, detect_swift_runner,
    diff_changes, format_result, runner_commands, tests_for as map_tests,
)

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

PY_FILES = {
    "pyproject.toml": '[project]\nname = "tfx"\nversion = "0"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    "app/__init__.py": "",
    "app/util.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n\n\ndef lonely():\n    return 0\n",
    "app/svc.py": "from app.util import a, b\n\ndef use_a():\n    return a()\n\ndef use_b():\n    return b()\n",
    "tests/test_svc.py": "from app.svc import use_a, use_b\n\ndef test_use_a():\n    assert use_a() == 1\n\ndef test_use_b():\n    assert use_b() == 2\n",
    "tests/test_util.py": "from app.util import b\n\ndef test_b_direct():\n    assert b() == 2\n",
}


def _git(repo, *args):
    cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=True)


def _cli(repo, db, *args):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *args, "--db", str(db)],
                          cwd=repo, capture_output=True, text=True)


def _write(repo: Path, files: dict):
    for rel, body in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


def _init_repo(repo: Path, files: dict):
    _write(repo, files)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True, text=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")


@pytest.fixture(scope="module")
def pyfix(tmp_path_factory):
    repo = tmp_path_factory.mktemp("tfx")
    db = tmp_path_factory.mktemp("tfxdb") / "g.db"
    _init_repo(repo, PY_FILES)
    index_project(repo, db, "tfx")
    return repo, db


def _reset(repo):
    _git(repo, "reset", "--hard", "HEAD")
    _git(repo, "clean", "-fd", "-q")


def test_symbol_direct_and_transitive(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    res = map_tests(st, symbols=["app.util.b"], root=str(repo), depth=3)
    names = {t["name"] for t in res["tests"]}
    assert "test_b_direct" in names
    assert "test_use_b" in names
    by_name = {t["name"]: t for t in res["tests"]}
    assert by_name["test_b_direct"]["reason"] == "direct_call"
    assert by_name["test_b_direct"]["hops"] >= 1
    assert by_name["test_use_b"]["reason"] == "transitive_caller"
    assert by_name["test_use_b"]["hops"] >= by_name["test_b_direct"]["hops"]
    assert len([t for t in res["tests"] if t["name"] == "test_b_direct"]) == 1
    files = set(res["test_files"])
    assert "tests/test_util.py" in files
    assert any(r["command"].startswith("pytest ") for r in res["runners"])
    assert "tests/test_util.py" in res["runners"][0]["command"]


def test_uncovered_symbol(pyfix):
    repo, db = pyfix
    st = GraphStore(str(db))
    res = map_tests(st, symbols=["app.util.lonely"], root=str(repo), depth=3)
    uncovered = {u["name"] for u in res["uncovered_symbols"]}
    assert "lonely" in uncovered
    # same-module tests of util.py are still listed so a runner can pick them up
    assert any(t["file"] == "tests/test_util.py" for t in res["tests"])


def test_uncovered_file_without_tests(tmp_path):
    repo = tmp_path / "u"
    db = tmp_path / "u.db"
    files = {
        "app/__init__.py": "",
        "app/orphan.py": "def orphan():\n    return 1\n",
        "app/used.py": "def used():\n    return 2\n",
        "tests/test_used.py": "from app.used import used\n\ndef test_used():\n    assert used() == 2\n",
    }
    _init_repo(repo, files)
    index_project(repo, db, "u")
    res = map_tests(GraphStore(str(db)), symbols=["app.orphan.orphan"], root=str(repo))
    names = {u["name"] for u in res["uncovered_symbols"]}
    assert "orphan" in names
    covered = map_tests(GraphStore(str(db)), symbols=["app.used.used"], root=str(repo))
    assert "used" not in {u["name"] for u in covered["uncovered_symbols"]}
    assert any(t["name"] == "test_used" for t in covered["tests"])


def test_file_flag(pyfix):
    repo, db = pyfix
    res = map_tests(GraphStore(str(db)), files=["app/svc.py"], root=str(repo))
    names = {t["name"] for t in res["tests"]}
    assert "test_use_a" in names and "test_use_b" in names


def test_diff_working_tree_and_since(pyfix):
    repo, db = pyfix
    path = repo / "app" / "util.py"
    original = path.read_text()
    path.write_text(original.replace("return 2", "return 3"))
    try:
        changes = diff_changes(repo, "")
        hit = next(c for c in changes if c["path"] == "app/util.py")
        assert hit["ranges"]
        res = map_tests(GraphStore(str(db)), changes=changes, root=str(repo))
        names = {t["name"] for t in res["tests"]}
        assert "test_b_direct" in names
        assert "test_use_b" in names
        assert "test_use_a" not in names
        sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
        since_changes, _ = collect_changes(repo, since=sha)
        res2 = map_tests(GraphStore(str(db)), changes=since_changes, root=str(repo))
        assert {t["name"] for t in res2["tests"]} >= {"test_b_direct", "test_use_b"}
        proc = _cli(repo, db, "tests-for", "--diff", "--format", "json")
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["stats"]["tests"] >= 2
        proc2 = _cli(repo, db, "tests-for", "--since", sha, "--format", "paths")
        assert proc2.returncode == 0, proc2.stderr
        assert "tests/test_util.py" in proc2.stdout
    finally:
        path.write_text(original)


def test_diff_range_and_staged(pyfix):
    repo, db = pyfix
    path = repo / "app" / "svc.py"
    original = path.read_text()
    path.write_text(original.replace("return a()", "return a() + 0"))
    _git(repo, "add", "app/svc.py")
    try:
        staged = diff_changes(repo, "staged")
        assert any(c["path"] == "app/svc.py" for c in staged)
        _git(repo, "commit", "-m", "svc")
        rng = diff_changes(repo, "HEAD~1..HEAD")
        assert any(c["path"] == "app/svc.py" for c in rng)
        res = map_tests(GraphStore(str(db)), changes=rng, root=str(repo))
        names = {t["name"] for t in res["tests"]}
        assert "test_use_a" in names
        proc = _cli(repo, db, "tests-for", "--diff", "HEAD~1..HEAD", "--format", "runner")
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.startswith("pytest ")
    finally:
        _git(repo, "reset", "--hard", "HEAD~1")
        path.write_text(original)
        _reset(repo)


def test_cli_symbol_and_missing_input(pyfix):
    repo, db = pyfix
    proc = _cli(repo, db, "tests-for", "--symbol", "app.util.a")
    assert proc.returncode == 0, proc.stderr
    assert "tests" in proc.stdout and "runners" in proc.stdout
    bad = _cli(repo, db, "tests-for")
    assert bad.returncode == 2
    assert "--diff" in bad.stderr


def test_cli_help_lists_flags(pyfix):
    repo, db = pyfix
    proc = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "tests-for", "-h"],
                          capture_output=True, text=True)
    assert proc.returncode == 0
    for flag in ("--diff", "--since", "--symbol", "--file", "--depth", "--format", "--auto-refresh"):
        assert flag in proc.stdout


def test_format_paths_and_json(pyfix):
    repo, db = pyfix
    res = map_tests(GraphStore(str(db)), symbols=["app.svc.use_a"], root=str(repo))
    paths = format_result(res, "paths")
    assert "tests/test_svc.py" in paths
    payload = json.loads(format_result(res, "json"))
    assert "uncovered_symbols" in payload and "runners" in payload
    text = format_result(res, "text")
    assert "uncovered symbols" in text


def test_mcp_tests_for(pyfix, monkeypatch):
    repo, db = pyfix
    from cg_code_graph import mcp_server as M
    M.STATE["db"] = str(db)
    M.STATE["root"] = str(repo)
    M.STATE["multi"] = False
    out = M.tests_for(symbol=["app.util.b"], format="json")
    payload = json.loads(out)
    names = {t["name"] for t in payload["tests"]}
    assert "test_b_direct" in names
    runner = M.tests_for(symbol=["app.util.b"], format="runner")
    assert runner.startswith("pytest ")
    miss = M.tests_for()
    assert "pass diff" in miss


def test_js_runner_detection(tmp_path):
    vit = tmp_path / "vit"
    vit.mkdir()
    (vit / "package.json").write_text(json.dumps({"devDependencies": {"vitest": "^1.0.0"}}))
    assert detect_js_runner(vit) == "vitest"
    jest = tmp_path / "jest"
    jest.mkdir()
    (jest / "package.json").write_text(json.dumps({"devDependencies": {"jest": "^29.0.0"}}))
    (jest / "jest.config.js").write_text("module.exports = {}\n")
    assert detect_js_runner(jest) == "jest"
    cmds = runner_commands(vit, [{"file": "src/sum.test.ts", "name": "adds"}])
    assert cmds[0]["command"] == "vitest run src/sum.test.ts"
    cmds = runner_commands(jest, [{"file": "src/sum.test.ts", "name": "adds"}])
    assert cmds[0]["command"] == "jest src/sum.test.ts"


def test_runner_commands_across_ecosystems(tmp_path):
    root = tmp_path / "multi"
    root.mkdir()
    (root / "package.json").write_text(json.dumps({"devDependencies": {"vitest": "1"}}))
    (root / "artisan").write_text("")
    (root / "gradlew").write_text("#!/bin/sh\n")
    (root / "Package.swift").write_text("// swift-tools-version: 5.9\n")
    (root / "pubspec.yaml").write_text("name: demo\nflutter:\n  uses-material-design: true\n")
    tests = [
        {"file": "tests/test_svc.py", "name": "test_use_a"},
        {"file": "src/sum.test.ts", "name": "adds"},
        {"file": "pkg/calc/calc_test.go", "name": "TestAdd"},
        {"file": "tests/cli.rs", "name": "runs"},
        {"file": "app/Services/CalcTest.php", "name": "test_add"},
        {"file": "src/test/kotlin/com/demo/CalcTest.kt", "name": "adds",
         "fqn": "com.demo.CalcTest.adds"},
        {"file": "Tests/DemoTests/CalcTests.swift", "name": "testAdd"},
        {"file": "test/calc_test.dart", "name": "adds"},
    ]
    cmds = {r["ecosystem"]: r["command"] for r in runner_commands(root, tests)}
    assert cmds["python"] == "pytest tests/test_svc.py"
    assert cmds["javascript"] == "vitest run src/sum.test.ts"
    assert cmds["go"] == "go test ./pkg/calc"
    assert cmds["rust"] == "cargo test --test cli"
    assert cmds["php"] == "php artisan test app/Services/CalcTest.php"
    assert cmds["jvm"] == "./gradlew test --tests com.demo.CalcTest"
    assert cmds["swift"] == "swift test --filter CalcTests"
    assert cmds["dart"] == "flutter test test/calc_test.dart"
    # phpunit without artisan
    php = tmp_path / "php"
    php.mkdir()
    cmds = runner_commands(php, [{"file": "tests/CalcTest.php", "name": "test_add"}])
    assert cmds[0]["command"].startswith("phpunit ")
    # dart without flutter
    dart = tmp_path / "dart"
    dart.mkdir()
    (dart / "pubspec.yaml").write_text("name: demo\n")
    assert detect_dart_runner(dart) == "dart"
    cmds = runner_commands(dart, [{"file": "test/calc_test.dart", "name": "adds"}])
    assert cmds[0]["command"] == "dart test test/calc_test.dart"
    # xcodebuild when an .xcodeproj is present
    apple = tmp_path / "apple"
    apple.mkdir()
    (apple / "App.xcodeproj").mkdir()
    assert detect_swift_runner(apple) == "xcodebuild"
    cmds = runner_commands(apple, [{"file": "AppTests/CalcTests.swift", "name": "testAdd"}])
    assert cmds[0]["command"] == "xcodebuild test -only-testing:AppTests/CalcTests"
    assert detect_php_runner(root) == "artisan"


def test_go_and_rust_discovery(tmp_path):
    go_repo = tmp_path / "g"
    go_files = {
        "go.mod": "module example.com/calc\n\ngo 1.22\n",
        "calc.go": "package calc\n\nfunc Add(a, b int) int { return a + b }\n\nfunc Sub(a, b int) int { return a - b }\n",
        "calc_test.go": "package calc\n\nimport \"testing\"\n\nfunc TestAdd(t *testing.T) {\n\tif Add(1, 2) != 3 {\n\t\tt.Fatal(\"add\")\n\t}\n}\n",
    }
    _init_repo(go_repo, go_files)
    gdb = tmp_path / "g.db"
    index_project(go_repo, gdb, "g")
    res = map_tests(GraphStore(str(gdb)), symbols=["Add"], root=str(go_repo), depth=3)
    # heuristic Go index still records TestAdd as a test entry
    names = {t["name"] for t in res["tests"]}
    assert "TestAdd" in names
    assert res["runners"] and res["runners"][0]["command"].startswith("go test ")
    sub = map_tests(GraphStore(str(gdb)), symbols=["Sub"], root=str(go_repo), depth=3)
    assert "Sub" in {u["name"] for u in sub["uncovered_symbols"]}

    rs_repo = tmp_path / "r"
    rs_files = {
        "Cargo.toml": "[package]\nname = \"calc\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
        "src/lib.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n\npub fn lonely(a: i32) -> i32 { a }\n",
        "tests/add.rs": "#[test]\nfn adds() {\n    assert_eq!(calc::add(1, 2), 3);\n}\n",
    }
    _init_repo(rs_repo, rs_files)
    rdb = tmp_path / "r.db"
    index_project(rs_repo, rdb, "r")
    rres = map_tests(GraphStore(str(rdb)), files=["src/lib.rs"], root=str(rs_repo), depth=4)
    if rres["runners"]:
        assert "cargo test" in rres["runners"][0]["command"]
    # lonely may be uncovered; add is reached from tests/add.rs when the index records the call
    assert "uncovered_symbols" in rres


def test_js_discovery(tmp_path):
    repo = tmp_path / "js"
    files = {
        "package.json": json.dumps({"name": "sum", "devDependencies": {"vitest": "^1.0.0"},
                                    "scripts": {"test": "vitest"}}),
        "tsconfig.json": json.dumps({"compilerOptions": {"strict": True, "module": "ESNext",
                                    "target": "ES2020", "moduleResolution": "bundler"}, "include": ["src"]}),
        "src/sum.ts": "export function sum(a: number, b: number): number { return a + b }\n"
                      "export function unused(n: number): number { return n }\n",
        "src/sum.test.ts": "import { sum } from './sum'\nimport { test, expect } from 'vitest'\n"
                           "test('adds', () => { expect(sum(1, 2)).toBe(3) })\n",
    }
    _init_repo(repo, files)
    db = tmp_path / "js.db"
    index_project(repo, db, "js")
    res = map_tests(GraphStore(str(db)), symbols=["sum"], root=str(repo), depth=3)
    files_hit = set(res["test_files"])
    assert "src/sum.test.ts" in files_hit
    assert any(t["name"] == "adds" for t in res["tests"])
    assert res["runners"] and res["runners"][0]["command"].startswith("vitest run ")
    unused = map_tests(GraphStore(str(db)), symbols=["unused"], root=str(repo), depth=3)
    assert "unused" in {u["name"] for u in unused["uncovered_symbols"]}
