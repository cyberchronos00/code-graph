"""Hermetic precision samples for `incomplete-cache-key`, `echo-suppression` and `two-writers` (#235).

Each rule has a true finding and a nearby negative that must stay silent, including Compose local state.
Fixtures are invented."""
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph import lint_async as LA  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402

FIX = ROOT / "tests" / "async_precision_fixture" / "kotlin"
_DB = {}


def db():
    if "db" not in _DB:
        pytest.importorskip("tree_sitter_kotlin")
        d = Path(tempfile.mkdtemp(prefix="cg-precision-"))
        index_project(FIX, d / "g.db", "precision")
        _DB["db"] = d / "g.db"
    return _DB["db"]


def findings(rule):
    return [f for f in LA.lint(GraphStore(db()))["findings"] if f["rule"] == rule]


def test_incomplete_cache_key_positive_and_negative():
    got = {(f["function"], tuple(f["missing"])) for f in findings("incomplete-cache-key")}
    assert ("app.Thumbnails.thumbnail", ("size",)) in got
    assert ("app.Thumbnails.icon", ("self.density",)) in got
    assert ("app.ComposeThumbs.Screen.thumbnail", ("self.size",)) in got
    assert not any(fn.endswith(".badge") or fn.endswith(".put") for fn, _ in got), got
    assert not any(fn.endswith("Screen.badge") for fn, _ in got), got
    assert ("app.ComposeThumbs.Screen", ("self.size",)) not in got


def test_echo_suppression_positive_and_negative():
    got = findings("echo-suppression")
    states = {f["state"] for f in got}
    assert "field:app.Editor.text" in states
    assert "field:app.EditorScreen.text" in states
    assert "field:app.GuardedEditor.text" not in states
    assert "field:app.GuardedEditorScreen.text" not in states
    editor = next(f for f in got if f["state"] == "field:app.Editor.text")
    assert editor["unsuppressed_writes"] and editor["suppressed_writes"]
    compose = next(f for f in got if f["state"] == "field:app.EditorScreen.text")
    assert compose["unsuppressed_writes"]


def test_two_writers_positive_and_negative():
    got = {f["state"] for f in findings("two-writers")}
    assert "field:app.DetailViewModel.title" in got
    assert "field:app.DetailScreen.title" in got
    assert "field:app.QuietDetail.title" not in got
    assert "field:app.QuietDetailScreen.title" not in got
