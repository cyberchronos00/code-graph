"""Go tests that start the project CLI in a subprocess (#126)."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
pytest.importorskip("tree_sitter_go")
from cg_code_graph.indexer import index_project  # noqa: E402

FIX = ROOT / "tests" / "go_subprocess_fixture"
MAIN = "function:example.com/gotool/cmd/tool.main"


def _index(tmp_path):
    os.environ["CG_GO_SCIP"] = "0"
    try:
        st = index_project(FIX, tmp_path / "go.db", "gotool")
    finally:
        os.environ.pop("CG_GO_SCIP", None)
    return st, sqlite3.connect(tmp_path / "go.db")


def test_go_subprocess_links_to_main(tmp_path):
    st, con = _index(tmp_path)
    rows = list(con.execute("select src, dst, attrs from edges where kind in ('TEST_CALLS', 'CALLS')"))
    linked = {}
    for src, dst, attrs in rows:
        a = json.loads(attrs or "{}")
        if a.get("via") == "subprocess":
            linked.setdefault(src, set()).add((dst, a.get("how")))
    dsts = {d for v in linked.values() for d, _h in v}
    hows = {h for v in linked.values() for _d, h in v}
    assert MAIN in dsts, linked
    assert "go run" in hows, linked
    assert "go test binary" in hows, linked
    assert "go binary" in hows, linked
    pr = (st.get("process_runs") or {})
    assert pr.get("linked", 0) >= 4, pr
    # git is not a project program
    assert not any("TestGit" in s for s in linked), linked
