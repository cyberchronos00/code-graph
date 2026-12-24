"""C# exact mode: synthetic scip-dotnet index mapped onto tree-sitter ids."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
pytest.importorskip("tree_sitter_c_sharp")
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.plugins.csharp.exact import csharp_ids  # noqa: E402
from cg_code_graph.plugins.scip.importer import NS_SEP, to_node  # noqa: E402

FIX = ROOT / "tests" / "csharp_exact_fixture"
SCIP = FIX / "index.scip"


def _index(tmp_path, root, name, **kw):
    db = tmp_path / "g.db"
    st = index_project(root, db, name, **kw)
    return st, sqlite3.connect(db)


def _edges(con, kind="CALLS"):
    return {(s, d): c for s, d, c in con.execute(
        "select src, dst, confidence from edges where kind=?", (kind,))}


def _csharp(st):
    return next(e for e in st["coverage"]["languages"] if e["language"] == "csharp")


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_CSHARP_SCIP", raising=False)
    monkeypatch.delenv("CG_CSHARP_SCIP_FILE", raising=False)
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("CG_NO_CACHE", raising=False)


def test_csharp_ids_and_ns_sep():
    assert NS_SEP["csharp"] == "."
    assert csharp_ids("scip-dotnet nuget . . Demo/Calc#") == ("class:Demo.Calc", "class")
    assert csharp_ids("scip-dotnet nuget . . Demo/Calc#Add().") == ("method:Demo.Calc.Add", "method")
    assert csharp_ids("scip-dotnet nuget . . Demo/Calc#.ctor().") == ("constructor:Demo.Calc.<init>", "constructor")
    assert csharp_ids("scip-dotnet nuget . . Demo/Calc#Value.") == ("property:Demo.Calc.Value", "property")
    kind, fqn, name = to_node("scip-dotnet nuget . . Demo/Calc#Add().", "csharp")
    assert (kind, fqn, name) == ("method", "Demo.Calc.Add", "Add")


def test_exact_mode_with_scip_flag(tmp_path, quiet):
    assert SCIP.is_file()
    st, con = _index(tmp_path, FIX, "csharp-exact", scip=[str(SCIP)])
    cs = st["plugins"]["csharp"]
    assert cs["mode"] == "scip" and cs["scip"]["source"] == "--scip"
    assert st["plugins"][f"scip:{SCIP}"]["status"].startswith("imported by the Csharp plugin")
    calls = _edges(con)
    assert calls[("method:Demo.Use.Go", "method:Demo.Calc.Add")] == "exact"
    assert calls[("method:Demo.Use.Go", "constructor:Demo.Calc.<init>")] == "exact"
    # Later.cs is not in the index, so its heuristic call stays
    assert calls[("method:Demo.Later.Go", "method:Demo.Use.Go")] == "heuristic"
    inst = _edges(con, "INSTANTIATES")
    assert inst[("method:Demo.Use.Go", "class:Demo.Calc")] == "exact"
    cov = _csharp(st)
    assert cov["status"] == "exact"
    assert "1 of 3 C# files not in the index keep heuristic calls" in cov["reason"]


def test_csharp_scip_file_env(tmp_path, quiet, monkeypatch):
    monkeypatch.setenv("CG_CSHARP_SCIP_FILE", str(SCIP))
    st, _ = _index(tmp_path, FIX, "csharp-exact-file")
    assert st["plugins"]["csharp"]["mode"] == "scip"
    assert st["plugins"]["csharp"]["scip"]["source"] == "CG_CSHARP_SCIP_FILE"


def test_opt_in_off_stays_heuristic(tmp_path, quiet):
    st, con = _index(tmp_path, FIX, "csharp-heur")
    assert st["plugins"]["csharp"]["mode"] == "heuristic"
    calls = _edges(con)
    assert calls[("method:Demo.Use.Go", "method:Demo.Calc.Add")] == "heuristic"
