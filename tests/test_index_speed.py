"""Indexing speed (#123): stats.timings, --profile, CG_JOBS graph equality and determinism."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from cg_code_graph.core.jobs import MIN_FILES, job_count
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
STAGES = ("discover", "parse_extract", "resolve", "framework", "db_write",
          "completeness", "starters", "total")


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


def _graph(db: Path) -> tuple:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    nodes = [tuple(r) for r in con.execute(
        "SELECT id, kind, name, fqn, file, line, end_line, module, doc, lang, entry_kind, attrs FROM nodes ORDER BY id")]
    edges = [tuple(r) for r in con.execute(
        "SELECT src, dst, kind, file, line, confidence, attrs, gate FROM edges ORDER BY src, dst, kind, file, line, gate")]
    con.close()
    return nodes, edges


def test_job_count_one_is_sequential(monkeypatch):
    monkeypatch.setenv("CG_JOBS", "1")
    assert job_count() == 1


def test_timings_and_profile_cli(tmp_path, monkeypatch):
    root = _write_tree(tmp_path / "proj", n=8)
    db = tmp_path / "g.db"
    monkeypatch.setenv("CG_JOBS", "1")
    st = index_project(root, db, "speed")
    timings = st.get("timings") or {}
    for key in STAGES:
        assert key in timings, key
        assert isinstance(timings[key], (int, float))
        assert 0 <= timings[key] < 3600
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
        env_jobs = jobs
        monkeypatch.setenv("CG_JOBS", env_jobs)
        st = index_project(root, db, "speed", redact_salt="speed-test-salt")
        assert st["timings"]["jobs"] == int(jobs)
        graphs.append(_graph(db))
    assert graphs[0] == graphs[1]
    # three consecutive parallel runs
    more = []
    monkeypatch.setenv("CG_JOBS", "4")
    for i in range(3):
        db = tmp_path / f"d{i}.db"
        index_project(root, db, "speed", redact_salt="speed-test-salt")
        more.append(_graph(db))
    assert more[0] == more[1] == more[2]


def test_example_django_jobs_equal(tmp_path, monkeypatch):
    root = ROOT / "examples" / "bookstore-django"
    seq, par = tmp_path / "seq.db", tmp_path / "par.db"
    monkeypatch.setenv("CG_JOBS", "1")
    index_project(root, seq, "dj", redact_salt="speed-test-salt")
    monkeypatch.setenv("CG_JOBS", "4")
    index_project(root, par, "dj", redact_salt="speed-test-salt")
    assert _graph(seq) == _graph(par)
