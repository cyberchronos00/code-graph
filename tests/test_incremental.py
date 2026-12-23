"""Native freshness metadata and incremental re-indexing (issue #304)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.freshness import inspect, load_files
from cg_code_graph.incremental import apply, changed_paths, update
from cg_code_graph.indexer import index_project


def _git(repo, *args):
    cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
           "-c", "commit.gpgsign=false", *args]
    return subprocess.run(cmd, capture_output=True, text=True)


def _cg(*args, cwd=None, env=None):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=cwd, capture_output=True, text=True,
                          env={**os.environ, "CG_NO_CACHE": "1", **(env or {})})


def _write_app(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    (root / "a.py").write_text("def hello():\n    return greet()\n\ndef greet():\n    return 1\n", encoding="utf-8")
    (root / "b.py").write_text("from a import hello\n\ndef world():\n    return hello()\n", encoding="utf-8")
    (root / "c.py").write_text("VALUE = 3\n", encoding="utf-8")


def _init_git(repo: Path):
    _write_app(repo)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True, text=True)
    _git(repo, "add", "a.py", "b.py", "c.py")
    assert _git(repo, "commit", "-m", "init").returncode == 0


def _graph_sig(db: Path) -> tuple:
    st = GraphStore(db)
    try:
        nodes = sorted((r["id"], r["kind"], r["file"], r["line"]) for r in st.q("SELECT id, kind, file, line FROM nodes"))
        edges = sorted((r["src"], r["dst"], r["kind"], r["file"], r["line"])
                       for r in st.q("SELECT src, dst, kind, file, line FROM edges"))
        return nodes, edges
    finally:
        st.db.close()


def test_index_records_git_head_and_file_hashes(tmp_path):
    repo = tmp_path / "repo"
    _init_git(repo)
    db = tmp_path / "g.db"
    index_project(repo, db, "repo")
    st = GraphStore(db)
    try:
        meta = st.meta()
        head = _git(repo, "rev-parse", "HEAD").stdout.strip()
        assert meta.get("git_head") == head
        assert meta.get("commit") == head
        assert meta.get("git_ref") == "main"
        assert meta.get("indexed_at")
        files = load_files(st)
        assert "a.py" in files and files["a.py"]["hash"] and files["a.py"]["size"] > 0
        assert files["a.py"]["mtime_ns"] > 0
    finally:
        st.db.close()
    report = inspect(str(db), str(repo))
    assert report["status"] == "fresh"
    assert report["git_head"] == report["head"]
    assert report["changed_files"] == 0


def test_status_cli_reports_stale_dirty_edit(tmp_path):
    repo = tmp_path / "repo"
    _init_git(repo)
    db = tmp_path / "g.db"
    index_project(repo, db, "repo")
    fresh = _cg("status", "--db", db, "--root", repo, "--json")
    assert fresh.returncode == 0
    body = json.loads(fresh.stdout)
    assert body["status"] == "fresh"
    (repo / "a.py").write_text("def hello():\n    return greet()\n\ndef greet():\n    return 2\n", encoding="utf-8")
    stale = _cg("status", "--db", db, "--root", repo, "--json")
    assert stale.returncode == 1
    body = json.loads(stale.stdout)
    assert body["status"] == "stale"
    assert body["dirty"] is True
    assert body["changed"] >= 1
    text = _cg("status", "--db", db, "--root", repo)
    assert "status: stale" in text.stdout
    assert "dirty: yes" in text.stdout


def test_non_git_mtime_hash_fallback(tmp_path):
    root = tmp_path / "plain"
    _write_app(root)
    db = tmp_path / "g.db"
    index_project(root, db, "plain")
    report = inspect(str(db), str(root))
    assert report["status"] == "fresh"
    assert report["git"] is False
    (root / "c.py").write_text("VALUE = 4\n", encoding="utf-8")
    report = inspect(str(db), str(root))
    assert report["status"] == "stale"
    assert report["changed"] >= 1
    info = update(root, str(db), "plain")
    assert info["mode"] in ("incremental", "full")
    assert inspect(str(db), str(root))["status"] == "fresh"
    st = GraphStore(db)
    try:
        names = {r["name"] for r in st.q("SELECT name FROM nodes")}
        assert "c" in names or any("VALUE" in (r["fqn"] or "") or r["name"] == "VALUE" for r in st.q("SELECT name, fqn FROM nodes"))
    finally:
        st.db.close()


def test_incremental_matches_full_index_after_edit_add_delete_rename(tmp_path):
    repo = tmp_path / "repo"
    _init_git(repo)
    db = tmp_path / "g.db"
    index_project(repo, db, "repo")

    (repo / "a.py").write_text("def hello():\n    return greet()\n\ndef greet():\n    return 9\n", encoding="utf-8")
    (repo / "d.py").write_text("from b import world\n\ndef run():\n    return world()\n", encoding="utf-8")
    (repo / "c.py").unlink()
    _git(repo, "mv", "b.py", "b2.py")
    (repo / "b2.py").write_text("from a import hello\n\ndef world():\n    return hello()\n", encoding="utf-8")

    files = changed_paths(repo, str(db))
    assert files
    assert any(p in files for p in ("a.py", "d.py", "c.py", "b.py", "b2.py"))

    info = update(repo, str(db), "repo")
    assert info["mode"] in ("incremental", "full", "metadata")

    full = tmp_path / "full.db"
    index_project(repo, full, "repo")
    inc_nodes, inc_edges = _graph_sig(db)
    full_nodes, full_edges = _graph_sig(full)
    inc_ids = {n[0] for n in inc_nodes}
    full_ids = {n[0] for n in full_nodes}
    assert "function:a.greet" in inc_ids or any(i.endswith("greet") or i.endswith(".greet") for i in inc_ids)
    missing = full_ids - inc_ids
    extra = inc_ids - full_ids
    # Allow file-node extras from either side only when both graphs contain the live symbols.
    assert inc_ids == full_ids, (sorted(full_ids - inc_ids), sorted(inc_ids - full_ids), info)
    assert inc_edges == full_edges
    after = inspect(str(db), str(repo))
    assert after["changed_files"] == 0
    assert after["status"] == "fresh"


def test_incremental_cli_and_auto_refresh(tmp_path):
    repo = tmp_path / "repo"
    _init_git(repo)
    db = tmp_path / "g.db"
    assert _cg("index", repo, "--db", db, "--name", "repo").returncode == 0
    (repo / "a.py").write_text("def hello():\n    return greet()\n\ndef greet():\n    return 7\n\ndef added():\n    return 1\n",
                               encoding="utf-8")
    p = _cg("index", repo, "--db", db, "--incremental")
    assert p.returncode == 0, p.stderr
    info = json.loads(p.stdout)
    assert info["mode"] in ("incremental", "full")
    found = _cg("search", "added", "--db", db)
    assert found.returncode == 0 and "added" in found.stdout
    (repo / "a.py").write_text(
        "def hello():\n    return greet()\n\ndef greet():\n    return 7\n\ndef added():\n    return 1\n\ndef later():\n    return 2\n",
        encoding="utf-8")
    refreshed = _cg("search", "later", "--db", db, "--auto-refresh")
    assert refreshed.returncode == 0
    assert "later" in refreshed.stdout
    (repo / "a.py").write_text(
        "def hello():\n    return greet()\n\ndef greet():\n    return 7\n\ndef added():\n    return 1\n\ndef later():\n    return 2\n\ndef envfn():\n    return 3\n",
        encoding="utf-8")
    env = _cg("search", "envfn", "--db", db, env={"CG_AUTO_REFRESH": "1"})
    assert env.returncode == 0
    assert "envfn" in env.stdout


def test_apply_direct_incremental_updates_nodes(tmp_path):
    repo = tmp_path / "repo"
    _init_git(repo)
    db = tmp_path / "g.db"
    index_project(repo, db, "repo")
    (repo / "a.py").write_text("def hello():\n    return greet()\n\ndef greet():\n    return 1\n\ndef extra():\n    return 0\n",
                               encoding="utf-8")
    dest = tmp_path / "out.db"
    files = changed_paths(repo, str(db))
    assert "a.py" in files
    info = apply(str(db), str(dest), repo, files)
    assert info["nodes"] > 0
    st = GraphStore(dest)
    try:
        names = {r["name"] for r in st.q("SELECT name FROM nodes")}
        assert "extra" in names
        meta = st.meta()
        assert meta.get("git_head")
        assert load_files(st)
    finally:
        st.db.close()


def test_status_missing_db(tmp_path):
    p = _cg("status", "--db", tmp_path / "nope.db")
    assert p.returncode == 2
    assert "missing" in p.stdout


def test_watch_poll_non_git_and_debounce(tmp_path, monkeypatch):
    from cg_code_graph import hooks
    from cg_code_graph import watch as W
    import threading

    root = tmp_path / "plain"
    _write_app(root)
    db = tmp_path / "g.db"
    index_project(root, db, "plain")
    calls = []

    def fake(*a, **k):
        calls.append(time.monotonic())
        return 0

    monkeypatch.setattr(hooks, "refresh", fake)
    evt = threading.Event()
    box = {}

    def target():
        box["rc"] = W.watch(str(root), str(db), backend="poll", interval=0.1, debounce=0.3,
                            stop=evt, out=lambda *_: None)

    th = threading.Thread(target=target)
    th.start()
    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and len(calls) < 1:
            time.sleep(0.05)
        assert calls
        base = len(calls)
        for i in range(3):
            (root / "a.py").write_text(f"def hello():\n    return {i}\n", encoding="utf-8")
            time.sleep(0.05)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and len(calls) < base + 1:
            time.sleep(0.05)
        time.sleep(0.6)
        assert len(calls) == base + 1
    finally:
        evt.set()
        th.join(timeout=5)
        assert not th.is_alive()


def test_mcp_status_reports_freshness(tmp_path):
    from cg_code_graph import mcp_server as M

    repo = tmp_path / "repo"
    _init_git(repo)
    db = tmp_path / "g.db"
    index_project(repo, db, "repo")
    old = dict(M.STATE)
    try:
        M.STATE.update(db=str(db), root=str(repo), multi=False, registry=None)
        text = M.status()
        assert "status: fresh" in text
        (repo / "a.py").write_text("def hello():\n    return 0\n", encoding="utf-8")
        M._STALE["key"] = None
        stale = M.status()
        assert "status: stale" in stale
    finally:
        M.STATE.clear()
        M.STATE.update(old)


def test_touch_without_content_change_stays_fresh(tmp_path):
    root = tmp_path / "plain"
    _write_app(root)
    db = tmp_path / "g.db"
    index_project(root, db, "plain")
    path = root / "a.py"
    later = time.time() + 5
    os.utime(path, (later, later))
    report = inspect(str(db), str(root))
    assert report["status"] == "fresh"
    assert report["changed"] == 0
