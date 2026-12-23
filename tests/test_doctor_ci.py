"""#242: `cg doctor --ci`, `cg setup ci`, and heuristic-fallback signaling on queries. Hermetic."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from cg_code_graph.doctor import CI_BOOTSTRAP, ci_class, ci_profile, render_ci, report
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
SWIFT = ROOT / "tests" / "platform_fixtures" / "xcode_app"


def cg(*args, env=None):
    return subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
        cwd=ROOT, capture_output=True, text=True,
        env={**os.environ, "CG_NO_CACHE": "1", "CG_NO_UPDATE_CHECK": "1", **(env or {})},
    )


def test_ci_class_folds_scip_and_broken():
    assert ci_class("exact") == "exact" and ci_class("scip") == "exact"
    assert ci_class("heuristic") == "heuristic"
    assert ci_class("unavailable") == "unavailable" and ci_class("broken") == "unavailable"


def test_ci_profile_classifies_fallback_and_bootstrap():
    r = {"languages": [
        {"language": "python", "mode": "exact", "why": "built-in parser"},
        {"language": "swift", "mode": "heuristic", "why": "no Swift toolchain",
         "fix": "install.sh --with swift"},
        {"language": "php", "mode": "unavailable", "why": "php not installed",
         "fix": "install PHP 8.2+"},
        {"language": "kotlin", "mode": "heuristic", "why": "scip-java not found"},
    ]}
    ci = ci_profile(r)
    by = {x["language"]: x for x in ci["languages"]}
    assert by["python"]["class"] == "exact" and by["python"]["supported_fallback"] is False
    assert "bootstrap" not in by["python"]
    assert by["swift"]["class"] == "heuristic" and by["swift"]["supported_fallback"] is True
    assert by["swift"]["bootstrap"] == "install.sh --with swift"
    assert by["php"]["class"] == "unavailable" and by["php"]["supported_fallback"] is False
    assert by["php"]["fallback"] is None
    assert by["kotlin"]["bootstrap"] == CI_BOOTSTRAP["kotlin"]
    assert ci["exact"] == ["python"] and ci["heuristic"] == ["swift", "kotlin"]
    assert ci["unavailable"] == ["php"] and ci["supported_fallback"] == ["swift", "kotlin"]
    assert "recipe" in ci and ci["recipe"] == "cg setup ci"
    text = render_ci({"cg": "0", "os": "Linux x86_64", "ci": ci})
    assert "supported fallback" in text and "bootstrap:" in text
    assert "php" in text and "unavailable" in text
    assert "cg setup ci" in text


def test_doctor_ci_cli_text_and_json(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("CG_NO_UPDATE_CHECK", "1")
    (tmp_path / "App.swift").write_text("let a = 1\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    r = report(tmp_path, ci=True)
    assert "ci" in r and r["ci"]["profile"] == "ci"
    langs = {x["language"]: x for x in r["ci"]["languages"]}
    assert set(langs) == {"python", "swift"}
    assert langs["python"]["class"] == "exact"
    assert langs["swift"]["class"] in ("exact", "heuristic", "unavailable")
    if langs["swift"]["class"] == "heuristic":
        assert langs["swift"]["supported_fallback"] is True
        assert langs["swift"].get("bootstrap")
    text = cg("doctor", tmp_path, "--ci").stdout
    assert "CI / cloud-agent image profile" in text
    assert "swift" in text and "python" in text
    assert "recipe: cg setup ci" in text
    plain = json.loads(cg("doctor", tmp_path, "--json").stdout)
    assert "ci" not in plain
    doc = json.loads(cg("doctor", tmp_path, "--ci", "--json").stdout)
    assert doc["ci"]["summary"] and {x["language"] for x in doc["ci"]["languages"]} == {"python", "swift"}


def test_setup_ci_prints_recipe_without_network():
    out = cg("setup", "ci")
    assert out.returncode == 0, out.stderr
    assert "CI / cloud-agent image profile" in out.stdout
    assert "user-directory bootstrap" in out.stdout
    assert "CG_SWIFT_INDEX" in out.stdout and "scip-java" in out.stdout
    assert "cg setup php" in out.stdout
    limited = cg("setup", "ci", "swift", "php")
    assert limited.returncode == 0, limited.stderr
    assert "swift" in limited.stdout
    bad = cg("setup", "ci", "cobol")
    assert bad.returncode == 2 and "unknown language" in bad.stderr
    order = cg("setup", "php", "ci")
    assert order.returncode == 2 and "put `ci` first" in order.stderr


def test_search_stats_brief_signal_heuristic_swift(tmp_path):
    db = tmp_path / "xc.db"
    index_project(SWIFT, db, "xcode-app")
    search = cg("search", "close", "--db", db)
    assert search.returncode == 0
    assert "App/Toolbar.swift:5" in search.stdout
    assert "coverage note:" in search.stdout and "heuristic only" in search.stdout
    miss = cg("search", "computedNameMissingXYZ", "--db", db)
    assert "coverage note:" in miss.stdout and "heuristic only" in miss.stdout
    raw = json.loads(cg("search", "close", "--db", db, "--json").stdout)
    assert "nodes" in raw and "coverage note" not in json.dumps(raw)
    stats = cg("stats", "--db", db).stdout
    assert "heuristic fallback: swift" in stats
    brief = cg("brief", "close the toolbar", "--db", db, "--root", SWIFT)
    assert brief.returncode == 0
    assert "coverage note:" in brief.stdout and "heuristic only" in brief.stdout


def test_mcp_doctor_ci_and_search_note(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    from cg_code_graph import mcp_server as M
    (tmp_path / "A.swift").write_text("func close() {}\n")
    txt = M.doctor(str(tmp_path), ci=True)
    assert "CI / cloud-agent image profile" in txt and "swift" in txt
    doc = json.loads(M.doctor(str(tmp_path), ci=True, json_output=True))
    assert doc["ci"]["profile"] == "ci"
    db = tmp_path / "xc.db"
    index_project(SWIFT, db, "xcode-app")
    old = dict(M.STATE)
    try:
        M.STATE["db"] = str(db)
        found = M.search("close")
        assert "coverage note:" in found and "heuristic only" in found
        stats = M.stats()
        assert "heuristic fallback: swift" in stats
    finally:
        M.STATE.clear()
        M.STATE.update(old)
