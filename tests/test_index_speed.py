"""Indexing speed (#123): stats.timings, --profile, CG_JOBS graph equality and determinism."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.graph_diff import assert_graphs_equal, graphs_equal
from cg_code_graph.core.jobs import MIN_FILES, job_count, set_jobs
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
STAGES = ("discover", "parse_extract", "resolve", "framework", "db_write",
          "completeness", "starters", "total")
EXAMPLES = (
    "bookstore-django",
    "bookstore-web",
    "bookstore-api",
    "bookstore-android",
    "bookstore-go",
    "bookstore-spring",
    "bookstore-flutter",
    "bookstore-ios",
    "bookstore-aspnet",
)


def _write_tree(root: Path, n: int = 40) -> Path:
    pkg = root / "app"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("from .mod0 import f0\n", encoding="utf-8")
    for i in range(n):
        (pkg / f"mod{i}.py").write_text(
            f"def f{i}(x):\n    return g{i}(x)\n\ndef g{i}(x):\n    return x + {i}\n",
            encoding="utf-8")
        if i:
            (pkg / f"mod{i}.py").write_text(
                f"from .mod{i-1} import f{i-1}\n\ndef f{i}(x):\n    return f{i-1}(x) + {i}\n",
                encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname = 'speedfix'\n", encoding="utf-8")
    return root


def _write_ts_tree(root: Path, n: int = 32) -> Path:
    src = root / "src"
    src.mkdir(parents=True)
    (root / "tsconfig.json").write_text(
        json.dumps({"compilerOptions": {"strict": True, "rootDir": "src", "module": "esnext",
                                        "target": "es2020", "moduleResolution": "bundler"},
                    "include": ["src"]}),
        encoding="utf-8")
    (root / "package.json").write_text(json.dumps({"name": "speed-ts", "type": "module"}), encoding="utf-8")
    (src / "mod0.ts").write_text("export function f0(x: number) { return x }\n", encoding="utf-8")
    for i in range(1, n):
        (src / f"mod{i}.ts").write_text(
            f"import {{ f{i-1} }} from './mod{i-1}'\n"
            f"export function f{i}(x: number) {{ return f{i-1}(x) + {i} }}\n",
            encoding="utf-8")
    return root


def test_job_count_one_is_sequential(monkeypatch):
    monkeypatch.setenv("CG_JOBS", "1")
    set_jobs(None)
    assert job_count() == 1


def test_jobs_cli_flag_overrides_env(tmp_path, monkeypatch):
    root = _write_tree(tmp_path / "proj", n=8)
    db = tmp_path / "g.db"
    monkeypatch.setenv("CG_JOBS", "4")
    env = {**os.environ, "CG_JOBS": "4", "PYTHONPATH": str(ROOT)}
    proc = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "index", str(root), "--db", str(db),
         "--jobs", "1", "--json"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["timings"]["jobs"] == 1
    set_jobs(None)


def test_timings_and_profile_cli(tmp_path, monkeypatch):
    root = _write_tree(tmp_path / "proj", n=8)
    db = tmp_path / "g.db"
    monkeypatch.setenv("CG_JOBS", "1")
    set_jobs(None)
    st = index_project(root, db, "speed")
    timings = st.get("timings") or {}
    for key in STAGES:
        assert key in timings, key
        assert isinstance(timings[key], (int, float))
        assert 0 <= timings[key] < 3600
    assert "extract" in timings and "edge_insert" in timings
    assert timings["jobs"] == 1
    assert "python" in (timings.get("plugins") or {})
    meta = GraphStore(db).meta()
    assert meta["stats"]["timings"]["total"] >= 0

    report = tmp_path / "prof.txt"
    env = {**os.environ, "CG_JOBS": "1", "PYTHONPATH": str(ROOT)}
    proc = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "index", str(root), "--db", str(tmp_path / "p.db"),
         "--profile", str(report), "--json"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert "timings" in out
    text = report.read_text(encoding="utf-8")
    assert "timings:" in text and "profile hotspots" in text
    assert "parse_extract" in proc.stderr

    prof = tmp_path / "run.prof"
    proc2 = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "index", str(root), "--db", str(tmp_path / "p2.db"),
         "--profile", str(prof), "--json"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert proc2.returncode == 0, proc2.stderr
    assert prof.is_file() and prof.stat().st_size > 0
    import pstats
    pstats.Stats(str(prof))

    stats = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "stats", "--db", str(db), "--json"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert stats.returncode == 0, stats.stderr
    doc = json.loads(stats.stdout)
    assert "timings" in (doc.get("stats") or {})


def test_jobs_graph_equality_and_determinism(tmp_path, monkeypatch):
    root = _write_tree(tmp_path / "proj", n=max(MIN_FILES + 4, 32))
    graphs = []
    for label, jobs in (("seq", "1"), ("par", "4"), ("par2", "4")):
        db = tmp_path / f"{label}.db"
        monkeypatch.setenv("CG_JOBS", jobs)
        set_jobs(None)
        st = index_project(root, db, "speed", redact_salt="speed-test-salt")
        assert st["timings"]["jobs"] == int(jobs)
        graphs.append(db)
    assert_graphs_equal(graphs[0], graphs[1])
    more = []
    monkeypatch.setenv("CG_JOBS", "4")
    set_jobs(None)
    for i in range(3):
        db = tmp_path / f"d{i}.db"
        index_project(root, db, "speed", redact_salt="speed-test-salt")
        more.append(db)
    assert graphs_equal(more[0], more[1]) and graphs_equal(more[1], more[2])


def test_ts_jobs_graph_equality(tmp_path, monkeypatch):
    root = _write_ts_tree(tmp_path / "tsproj", n=max(MIN_FILES + 4, 28))
    seq, par = tmp_path / "seq.db", tmp_path / "par.db"
    monkeypatch.setenv("CG_JOBS", "1")
    set_jobs(None)
    index_project(root, seq, "ts", redact_salt="speed-test-salt")
    monkeypatch.setenv("CG_JOBS", "4")
    set_jobs(None)
    index_project(root, par, "ts", redact_salt="speed-test-salt")
    assert_graphs_equal(seq, par)


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_jobs_equal(tmp_path, monkeypatch, name):
    root = ROOT / "examples" / name
    if not root.is_dir():
        pytest.skip(f"missing example {name}")
    seq, par = tmp_path / "seq.db", tmp_path / "par.db"
    monkeypatch.setenv("CG_JOBS", "1")
    set_jobs(None)
    st1 = index_project(root, seq, name, redact_salt="speed-test-salt")
    monkeypatch.setenv("CG_JOBS", "4")
    set_jobs(None)
    st4 = index_project(root, par, name, redact_salt="speed-test-salt")
    if (st1.get("nodes") or 0) == 0 and (st4.get("nodes") or 0) == 0:
        pytest.skip(f"{name} produced an empty graph (toolchain missing)")
    assert_graphs_equal(seq, par)
