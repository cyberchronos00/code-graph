"""Response shapes on routes and response keys read by PHP / TS clients."""
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
from cg_code_graph.payload import Checker  # noqa: E402
from cg_code_graph import query as Q  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.routes import routes_report  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.link import link, write_match_report  # noqa: E402

needs_php = pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

ELYSIA = ROOT / "tests" / "response_elysia_fixture"
LARAVEL = ROOT / "tests" / "response_laravel_fixture"
PHP_CLIENT = ROOT / "tests" / "response_php_client_fixture"
TS_CLIENT = ROOT / "tests" / "response_ts_client_fixture"


def _index(root: Path, name: str):
    d = Path(tempfile.mkdtemp(prefix=f"cg-resp-{name}-"))
    db = d / "g.db"
    index_project(root, db, name)
    return db


def _nodes(db, kind):
    c = sqlite3.connect(db)
    return {r[0]: json.loads(r[1] or "{}") for r in c.execute(
        "SELECT id, attrs FROM nodes WHERE kind=?", (kind,))}


def _calls(db):
    c = sqlite3.connect(db)
    return [(r[0], r[1], json.loads(r[2] or "{}")) for r in c.execute(
        "SELECT src, dst, attrs FROM edges WHERE kind='HTTP_CALLS'")]


def _resp_issues(ra, call):
    checker = Checker({}, {}, "web", "api")
    found = []

    def add(kind, sev, msg, **kw):
        found.append({"kind": kind, "severity": sev, "message": msg, **kw})

    checker.check_response(ra, call, add)
    return found


SHAPE_200 = {"response": {"shapes": [{
    "status": 200,
    "file": "src/index.ts",
    "line": 8,
    "keys": {
        "id": {"type": "string", "optional": False, "nullable": False},
        "status": {"type": "string", "optional": False, "nullable": False},
        "amount": {"type": "numeric", "optional": False, "nullable": False},
    },
}]}}


def test_payload_response_missing_case_type_and_coalesce():
    missing = _resp_issues(SHAPE_200, {"response_keys": [
        {"key": "payment_id", "file": "ShopClient.php", "line": 12},
    ], "at": "ShopClient.php:12"})
    assert [i["kind"] for i in missing] == ["response_missing_key"]
    assert missing[0]["severity"] == "high"
    assert "payment_id" in missing[0]["message"]

    coal = _resp_issues(SHAPE_200, {"response_keys": [
        {"key": "note", "coalesce": True, "file": "ShopClient.php", "line": 20},
    ]})
    assert coal[0]["kind"] == "response_missing_key" and coal[0]["severity"] == "medium"

    case = _resp_issues(SHAPE_200, {"response_keys": [
        {"key": "Status", "file": "shop.ts", "line": 4},
    ]})
    assert case[0]["kind"] == "response_case_mismatch"

    typed = _resp_issues(SHAPE_200, {"response_keys": [
        {"key": "amount", "type": "string", "file": "shop.ts", "line": 5},
    ]})
    assert typed[0]["kind"] == "response_type"

    ok = _resp_issues(SHAPE_200, {"response_keys": [
        {"key": "id", "type": "string"}, {"key": "status", "type": "string"},
    ]})
    assert ok == []

    passed = _resp_issues(SHAPE_200, {"response_keys": []})
    assert passed == []


def test_api_calls_prints_response_keys():
    rows = [{
        "endpoint": "http:POST /payments",
        "attrs": {},
        "routes": [{"route": "route:POST /payments", "confidence": "resolved",
                    "controller": ["method:Pay::create"]}],
        "calls": [{
            "caller": "method:App\\Services\\ShopClient::createPayment",
            "at": "app/Services/ShopClient.php:12",
            "confidence": "resolved",
            "body_keys": {"keys": ["order_id", "amount"], "conditional": []},
            "response_keys": [{"key": "payment_id", "path": None, "line": 13, "file": "ShopClient.php"}],
        }],
    }]
    text = Q.render_api_calls(rows)
    assert "      body keys: order_id, amount" in text
    assert "      response keys: payment_id" in text


@needs_node
def test_elysia_response_shapes(tmp_path):
    db = _index(ELYSIA, "elysia")
    routes = _nodes(db, "route")
    post = routes["route:POST /payments"]["response"]["shapes"]
    by_status = {s["status"]: s["keys"] for s in post}
    assert set(by_status[200]) == {"id", "status"}
    assert by_status[200]["id"]["type"] == "string"
    assert set(by_status[422]) == {"error"}

    get = routes["route:GET /payments/{id}"]["response"]["shapes"][0]["keys"]
    assert get["note"]["optional"] is True
    assert get["cancelled"]["nullable"] is True
    assert get["id"]["type"] == "string"

    named = routes["route:POST /refunds"]["response"]["shapes"][0]["keys"]
    assert set(named) == {"id", "status"}

    missing = routes["route:POST /missing-model"].get("response") or {}
    assert not (missing.get("shapes") or [])

    report = routes_report(GraphStore(db))
    item = next(i for i in report["items"] if i["route"] == "route:POST /payments")
    assert item["response"]["shapes"][0]["status"] == 200
    assert "id" in item["response"]["shapes"][0]["keys"]


@needs_php
def test_laravel_json_and_resource_shapes():
    db = _index(LARAVEL, "laravel")
    routes = _nodes(db, "route")
    store = routes["route:POST /api/books"]["response"]["shapes"][0]
    assert store["status"] == 201
    assert store["keys"]["id"]["type"] == "integer"
    assert store["keys"]["title"]["type"] == "string"
    assert store["keys"]["available"]["type"] == "boolean"

    plain = routes["route:GET /api/plain"]["response"]["shapes"][0]["keys"]
    assert plain["ok"]["type"] == "boolean"

    show = routes["route:GET /api/books/{id}"]["response"]["shapes"][0]["keys"]
    assert "data" in show
    inner = show["data"]["children"]
    assert set(inner) >= {"id", "title", "price"}
    assert inner["price"]["type"] == "integer"
    assert inner["note"]["optional"] is True

    index = routes["route:GET /api/books"]["response"]["shapes"][0]["keys"]
    assert index["data"]["many"] is True
    assert "title" in (index["data"]["children"] or {})

    report = routes_report(GraphStore(db))
    item = next(i for i in report["items"] if i["route"] == "route:POST /api/books")
    assert item["response"]["shapes"][0]["keys"]["title"]["type"] == "string"


@needs_php
def test_php_client_response_reads():
    db = _index(PHP_CLIENT, "phpcli")
    calls = _calls(db)
    by_path = {}
    for src, dst, attrs in calls:
        by_path.setdefault(dst, []).append((src, attrs))

    def keys_of(substr):
        hits = [attrs for dst, rows in by_path.items() if substr in dst for _src, attrs in rows]
        out = []
        for a in hits:
            out += a.get("response_keys") or []
        return out

    helper = keys_of("POST /payments")
    assert any(k["key"] == "payment_id" for k in helper), helper

    refund = keys_of("/refunds")
    assert any(k["key"] == "refund_id" for k in refund), refund

    status = keys_of("GET /payments/1")
    names = {k["key"] for k in status}
    assert "status" in names
    assert "note" in names
    assert any(k["key"] == "note" and k.get("coalesce") for k in status)
    assert any(k["key"] == "id" and k.get("path") == "data" for k in status)

    title = keys_of("/books/1")
    assert any(k["key"] == "title" for k in title), title

    plain = [attrs for dst, rows in by_path.items() if dst.endswith("/plain") or dst.endswith("plain")
             for _src, attrs in rows]
    assert plain
    assert not any(a.get("response_keys") for a in plain)

    text = Q.render_api_calls(Q.api_calls(GraphStore(db), "all"))
    assert "response keys:" in text
    assert "payment_id" in text


@needs_node
def test_ts_client_response_reads():
    db = _index(TS_CLIENT, "tscli")
    calls = _calls(db)

    def keys(substr):
        out = []
        for _src, dst, attrs in calls:
            if substr in dst:
                out += attrs.get("response_keys") or []
        return {((k.get("path") + ".") if k.get("path") else "") + k["key"]: k for k in out}

    axios = keys("/payments/1")
    assert "status" in axios

    typed = keys("/payments/typed")
    assert "id" in typed
    assert "status" in typed and "amount" in typed

    fetch = keys("/payments/inline")
    assert "status" in fetch

    dest = keys("/payments/destructure")
    assert "id" in dest and "status" in dest

    tfetch = keys("/payments/typed-fetch")
    assert "id" in tfetch and "status" in tfetch and "amount" in tfetch

    all_keys = []
    for _src, _dst, attrs in calls:
        all_keys += attrs.get("response_keys") or []
    assert any(k["key"] == "note" and k.get("coalesce") for k in all_keys), all_keys

    helper = keys("/payments/helper")
    assert "payment_id" in helper

    text = Q.render_api_calls(Q.api_calls(GraphStore(db), "all"))
    assert "response keys:" in text


@needs_php
@needs_node
def test_link_report_response_missing_key(tmp_path):
    client = _index(PHP_CLIENT, "phpcli")
    server = _index(ELYSIA, "elysia")
    out = tmp_path / "ws.db"
    res = link(str(server), str(client), str(out), backend_name="payments", frontend_name="shop")
    kinds = {i["kind"] for i in res.get("payload_issues") or []}
    assert "response_missing_key" in kinds
    msg = next(i["message"] for i in res["payload_issues"]
               if i["kind"] == "response_missing_key" and "payment_id" in i["message"])
    assert "payment_id" in msg

    report = tmp_path / "link"
    write_match_report(res, str(report))
    md = (tmp_path / "link.md").read_text()
    assert "Payload / contract issues" in md
    assert "response_missing_key" in md
    assert "payment_id" in md


@needs_node
def test_link_report_response_case_and_type(tmp_path):
    client = _index(TS_CLIENT, "tscli")
    server = _index(ELYSIA, "elysia")
    out = tmp_path / "ws.db"
    res = link(str(server), str(client), str(out), backend_name="payments", frontend_name="shop")
    kinds = {i["kind"] for i in res.get("payload_issues") or []}
    assert "response_case_mismatch" in kinds
    assert "response_type" in kinds
    report = tmp_path / "link"
    write_match_report(res, str(report))
    md = (tmp_path / "link.md").read_text()
    assert "response_case_mismatch" in md
    assert "response_type" in md
    assert "Status" in md
    assert "cancelled" in md
