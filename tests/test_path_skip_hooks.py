"""Elysia / Express / Hono hooks that skip paths themselves guard only matching routes (#186)."""
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sample import EXTRACTOR_DEPS  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.routes import render_routes, routes_report  # noqa: E402

pytestmark = pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")

FX = ROOT / "tests" / "ts_fixtures" / "path-skip-api"
_S: dict = {}


def build() -> dict:
    if _S:
        return _S
    from cg_code_graph.indexer import index_project
    d = Path(tempfile.mkdtemp(prefix="codegraph-path-skip-"))
    _S["stats"] = index_project(FX, d / "fx.db", "path-skip-api")
    _S["db"] = d / "fx.db"
    return _S


def routes():
    return {r[0]: json.loads(r[1] or "{}") for r in sqlite3.connect(build()["db"]).execute(
        "SELECT id, attrs FROM nodes WHERE kind='route'")}


def names(attrs):
    out = []
    for m in attrs.get("middleware") or []:
        out.append(m.get("name") if isinstance(m, dict) else m)
    return out


def rendered():
    st = GraphStore(build()["db"])
    return render_routes(routes_report(st), st)


def test_negated_startswith_guards_only_matching_routes():
    r = routes()
    assert names(r["route:POST /orders"]) == ["signed (onRequest)"]
    assert r["route:POST /orders"]["middleware"][0]["checks"]["rejects"] == [401]
    assert names(r["route:GET /orders/{id}"]) == ["signed (onRequest)"]
    assert names(r["route:GET /health"]) == []
    text = rendered()
    assert "GET /health" in text and "NO AUTH" in text.split("GET /health", 1)[1].split("\n", 1)[0]
    assert "guards: signed (onRequest) [auth]" in text.split("POST /orders", 1)[1]


def test_skip_list_forms_leave_open_paths_unguarded():
    r = routes()
    # pathname === '/ping' skips /ping
    assert names(r["route:GET /ping"]) == []
    assert any("onBeforeHandle" in n for n in names(r["route:GET /status"]))
    # same-file const array OPEN.includes(pathname)
    assert names(r["route:GET /live"]) == []
    assert names(r["route:GET /ready"]) == []
    assert any("onBeforeHandle" in n for n in names(r["route:POST /pay"]))
    # regex .test(pathname)
    assert names(r["route:GET /probe"]) == []
    assert any("onBeforeHandle" in n for n in names(r["route:POST /charge"]))
    # url.includes('/pub/')
    assert names(r["route:GET /pub/info"]) == []
    assert any("onBeforeHandle" in n for n in names(r["route:POST /internal/run"]))


def test_complex_path_condition_stays_listed_as_unknown():
    r = routes()
    for rid in ("route:GET /alpha", "route:POST /beta"):
        assert any("maybe-gate" in n or "onBeforeHandle" in n for n in names(r[rid])), rid
        assert r[rid].get("guard_scope") == "unknown", rid
        mw = r[rid]["middleware"][0]
        assert isinstance(mw, dict) and mw.get("guard_scope") == "unknown", rid
    text = rendered()
    assert "may not apply" in text.split("GET /alpha", 1)[1].split("POST /beta", 1)[0]


def test_express_and_hono_early_return_next():
    r = routes()
    assert names(r["route:GET /ex/health"]) == []
    assert names(r["route:POST /ex/orders"]), r["route:POST /ex/orders"]
    assert names(r["route:GET /ho/health"]) == []
    assert names(r["route:POST /ho/orders"]), r["route:POST /ho/orders"]
    text = rendered()
    assert "NO AUTH" in text.split("GET /ex/health", 1)[1].split("\n", 1)[0]
    assert "NO AUTH" in text.split("GET /ho/health", 1)[1].split("\n", 1)[0]
