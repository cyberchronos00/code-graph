"""DFIR category queries and on-disk SHA-256 matching (#128 Stage 3)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from cg_code_graph.core.store import GraphStore
from cg_code_graph.dfir import CATEGORIES, dfir, match_on_disk
from cg_code_graph.indexer import index_project
from cg_code_graph.plugins.binaries.pe import build_minimal_pe


def _write(root: Path, files: dict) -> Path:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    return root


def test_categories_cover_required_names():
    for name in ("process-injection", "credential-access", "persistence", "crypto", "anti-analysis", "networking"):
        assert name in CATEGORIES and CATEGORIES[name]


def test_dfir_crypto_paths_from_pe_and_source(tmp_path):
    blob = build_minimal_pe(imports=["CryptEncrypt"], exports=["SampleExport"])
    src = '''
import ctypes
def encrypt():
    ctypes.windll.advapi32.CryptEncrypt
'''
    root = _write(tmp_path / "fx", {"sample.dll": blob, "app.py": src})
    db = tmp_path / "fx.db"
    index_project(root, db, "fx")
    st = GraphStore(db)
    res = dfir(st, "crypto")
    apis = {h["api"] for h in res["hits"]}
    assert "library:advapi32.dll#CryptEncrypt" in apis
    hit = next(h for h in res["hits"] if h["api"] == "library:advapi32.dll#CryptEncrypt")
    kinds = {p["node_kind"] for p in hit["paths"]}
    nodes = {p["node"] for p in hit["paths"]}
    assert "binary" in kinds
    assert "binary:sample.dll" in nodes
    assert any(p["node_kind"] in {"function", "module"} or (p.get("file") or "").endswith("app.py") for p in hit["paths"])
    assert hit["paths"][0]["path"]  # evidence chain


def test_dfir_unknown_category():
    class _Empty:
        def q(self, *a, **k):
            return []
    try:
        dfir(_Empty(), "not-a-category")
        assert False, "expected ValueError"
    except ValueError as ex:
        assert "unknown DFIR category" in str(ex)


def test_ondisk_hash_match(tmp_path):
    blob = build_minimal_pe(imports=["CryptEncrypt"])
    root = _write(tmp_path / "proj", {"bin/sample.dll": blob})
    db = tmp_path / "proj.db"
    index_project(root, db, "proj")
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "sample.dll").write_bytes(blob)
    (samples / "other.dll").write_bytes(build_minimal_pe(imports=["CryptDecrypt"]))
    st = GraphStore(db)
    matched = match_on_disk(st, str(samples))
    assert matched["matched"]
    row = matched["matched"][0]
    assert row["binary"] == "binary:bin/sample.dll"
    assert row["sha256"] == hashlib.sha256(blob).hexdigest()
    assert row["disk"].endswith("sample.dll")
    res = dfir(st, "crypto", match_dir=str(samples))
    assert res["match"]["matched"]


def test_cli_dfir_json(tmp_path):
    import subprocess, sys
    blob = build_minimal_pe(imports=["VirtualAllocEx"])
    root = _write(tmp_path / "cli", {"inj.dll": blob})
    db = tmp_path / "cli.db"
    index_project(root, db, "cli")
    proc = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "dfir", "process-injection", "--db", str(db), "--json"],
        capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[1]),
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["category"] == "process-injection"
    assert any(h["api"].endswith("#VirtualAllocEx") for h in data["hits"])
