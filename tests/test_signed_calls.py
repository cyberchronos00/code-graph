"""Signed service-to-service calls: guard reject statuses, checked headers, client signing, missing_header (#189)."""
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
from cg_code_graph.guard_checks import (  # noqa: E402
    format_client_headers, format_guard_checks, scan_guard, scan_js_guard,
)
from cg_code_graph.link import link  # noqa: E402
from cg_code_graph.payload import Checker  # noqa: E402
from cg_code_graph import query as Q  # noqa: E402
from cg_code_graph.routes import render_routes, routes_report  # noqa: E402

pytestmark = pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")

SERVER = ROOT / "tests" / "ts_fixtures" / "signed-guard-api"
CLIENT = ROOT / "tests" / "ts_fixtures" / "signed-client"
_S: dict = {}


def build() -> dict:
    if _S:
        return _S
    from cg_code_graph.indexer import index_project
    d = Path(tempfile.mkdtemp(prefix="codegraph-signed-"))
    _S["server_stats"] = index_project(SERVER, d / "server.db", "ledger-api")
    _S["client_stats"] = index_project(CLIENT, d / "client.db", "ledger-web")
    _S["server"] = d / "server.db"
    _S["client"] = d / "client.db"
    _S["link"] = d / "link.db"
    _S["link_res"] = link(str(_S["server"]), str(_S["client"]), str(_S["link"]),
                          backend_name="ledger-api", frontend_name="ledger-web")
    return _S


def routes():
    return {r[0]: json.loads(r[1] or "{}") for r in sqlite3.connect(build()["server"]).execute(
        "SELECT id, attrs FROM nodes WHERE kind='route'")}


def mw(attrs, prefix):
    for m in attrs.get("middleware") or []:
        name = m.get("name") if isinstance(m, dict) else m
        if name and name.startswith(prefix):
            return m
    raise AssertionError(prefix)


def test_scan_guard_lists_every_reject_and_header():
    text = """
    {
      if (!secret) { set.status = 503; return 'hold' }
      const sig = request.headers.get('X-Ledger-Signature')
      const ts = request.headers.get('X-Ledger-Timestamp')
      if (!sig || !ts) { set.status = 401; return 'no' }
    }
    """
    chk = scan_guard(text)
    assert chk["rejects"] == [401, 503]
    assert chk["headers"] == ["X-Ledger-Signature", "X-Ledger-Timestamp"]
    hold = scan_guard("{ if (!ready) { set.status = 503; return } }")
    assert hold["rejects"] == [503]
    assert "headers" not in hold
    fastify = scan_guard("{ if (!request.headers.authorization) reply.code(401).send() }")
    assert fastify["rejects"] == [401]
    assert fastify["headers"] == ["authorization"]


def test_elysia_and_express_guards_record_rejects_headers_and_hmac():
    r = routes()
    ely = mw(r["route:POST /ledger/charge"], "ledger-signed")
    assert ely["checks"]["rejects"] == [401, 503]
    assert ely["checks"]["headers"] == ["X-Ledger-Signature", "X-Ledger-Timestamp"]
    assert ely["checks"]["scheme"] == "hmac"
    assert ely["checks"].get("timestamp") is True
    hold = mw(r["route:GET /hold/ping"], "hold-only")
    assert hold["checks"]["rejects"] == [503]
    express = mw(r["route:POST /ex/charge"], "ledgerGate")
    assert express["checks"]["rejects"] == [401, 503]
    assert {h.lower() for h in express["checks"]["headers"]} == {"x-ledger-signature", "x-ledger-timestamp"}
    assert express["checks"]["scheme"] == "hmac"


def test_cg_routes_prints_rejects_headers_scheme_and_auth_only_from_401():
    st = GraphStore(build()["server"])
    text = render_routes(routes_report(st), st)
    charge = text.split("POST /ledger/charge", 1)[1].split("\n\n", 1)[0]
    assert "ledger-signed (onRequest) [auth] rejects 401/503; headers X-Ledger-Signature, X-Ledger-Timestamp; hmac" in charge
    hold = text.split("GET /hold/ping", 1)[1].split("\n\n", 1)[0]
    assert "hold-only (onRequest)" in hold
    assert "rejects 503" in hold
    assert "[auth]" not in hold.split("guards:", 1)[1].split("\n", 1)[0]
    express = text.split("POST /ex/charge", 1)[1].split("\n\n", 1)[0]
    assert "rejects 401/503" in express
    assert "[auth]" in express


def test_client_headers_and_hmac_on_http_calls_and_api_calls():
    st = GraphStore(build()["client"])
    edges = list(st.q("SELECT src, dst, attrs FROM edges WHERE kind='HTTP_CALLS'"))
    by_src = {e["src"]: json.loads(e["attrs"] or "{}") for e in edges}
    fetch = next(a for s, a in by_src.items() if s.endswith("chargeFetch") or "chargeFetch" in s)
    axios = next(a for s, a in by_src.items() if "chargeAxios" in s)
    bare = next(a for s, a in by_src.items() if "chargeBare" in s)
    names = lambda a: [h["name"] if isinstance(h, dict) else h for h in a.get("headers") or []]
    signed = lambda a: {h["name"]: h.get("signed") for h in a.get("headers") or [] if isinstance(h, dict)}
    assert names(fetch) == ["X-Ledger-Signature", "X-Ledger-Timestamp"]
    assert signed(fetch)["X-Ledger-Signature"] == "hmac"
    assert names(axios) == ["X-Ledger-Signature", "X-Ledger-Timestamp"]
    assert signed(axios)["X-Ledger-Signature"] == "hmac"
    assert names(bare) == []
    text = Q.render_api_calls(Q.api_calls(st, "/ledger/charge"))
    assert "headers: X-Ledger-Signature (hmac), X-Ledger-Timestamp" in text


def test_link_missing_header_low_when_client_omits_guard_header():
    res = build()["link_res"]
    issues = [i for i in res.get("payload_issues") or [] if i["kind"] == "missing_header"]
    assert issues, res.get("payload_issues")
    assert all(i["severity"] == "low" for i in issues)
    bare = [i for i in issues if "chargeBare" in (i.get("client_at") or "") or "chargeBare" in json.dumps(i)]
    # the bare fetch sends none of the required headers
    assert any("X-Ledger-Signature" in i["message"] for i in issues)
    signed_ok = [i for i in issues if "chargeFetch" in json.dumps(i) or "chargeAxios" in json.dumps(i)]
    assert not signed_ok
    assert bare or any("does not send" in i["message"] for i in issues)


def test_checker_missing_header_unit():
    checker = Checker({}, {}, "web", "api")
    route = {"uri": "/ledger/charge", "method": "POST",
             "middleware": [{"name": "ledger-signed (onRequest)",
                             "checks": {"effect": "rejects", "rejects": [401, 503],
                                        "headers": ["X-Ledger-Signature", "X-Ledger-Timestamp"],
                                        "scheme": "hmac"}}]}
    missing = checker.check("http:POST /ledger/charge", "route:POST /ledger/charge", route,
                            {"at": "src/charge.ts:1", "headers": []})
    assert [i["kind"] for i in missing] == ["missing_header"]
    assert missing[0]["severity"] == "low"
    ok = checker.check("http:POST /ledger/charge", "route:POST /ledger/charge", route,
                       {"at": "src/charge.ts:2",
                        "headers": [{"name": "X-Ledger-Signature", "signed": "hmac"},
                                    {"name": "X-Ledger-Timestamp"}]})
    assert not any(i["kind"] == "missing_header" for i in ok)


def test_php_withheaders_unit_from_facts():
    """Header extraction from Laravel Http facts, without a PHP runtime."""
    from cg_code_graph.plugins.php.http_client import ClientEval

    class Fn:
        facts = []
        params = []
        cls = "App\\Services\\LedgerClient"
        id = "method:App\\Services\\LedgerClient::charge"
        name = "charge"

    class Prog:
        all_funcs = []
        def find_method(self, cls, name):
            return None
        def type_of(self, d, fn, env):
            return set()

    ev = ClientEval(Prog(), None, type("P", (), {"root": ROOT})())
    fact = {
        "m": "post",
        "recv": {
            "k": "mcall", "m": "withHeaders",
            "args": [{"k": "arr", "items": [
                {"key": {"k": "str", "v": "X-Ledger-Signature"},
                 "v": {"k": "func", "n": "hash_hmac", "args": []}},
                {"key": {"k": "str", "v": "X-Ledger-Timestamp"},
                 "v": {"k": "func", "n": "time", "args": []}},
            ]}],
            "of": {"k": "var", "n": "http"},
        },
        "args": [],
    }
    got = ev.headers_of(Fn(), fact)
    assert [h["name"] for h in got] == ["X-Ledger-Signature", "X-Ledger-Timestamp"]
    assert got[0].get("signed") == "hmac"
    assert format_client_headers(got) == "X-Ledger-Signature (hmac), X-Ledger-Timestamp"
    assert format_guard_checks({"rejects": [401, 503], "headers": ["X-Ledger-Signature"], "scheme": "hmac"}) == \
        "rejects 401/503; headers X-Ledger-Signature; hmac"


def test_helper_one_level_hmac_from_imported_verify():
    checks = scan_js_guard(SERVER, "src/index.ts", 6)
    assert checks["scheme"] == "hmac"
    assert checks["headers"] == ["X-Ledger-Signature", "X-Ledger-Timestamp"]
    assert 401 in checks["rejects"] and 503 in checks["rejects"]
