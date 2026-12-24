"""Issue #42 remaining: third-party HTTP hosts across languages, native SDKs, SSRF / plaintext / hardcoded keys."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.external import external  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import match_endpoint  # noqa: E402
from cg_code_graph.query import impact  # noqa: E402

FX = ROOT / "tests" / "external_fixture"
STRIPE = "external:https:api.stripe.com:443"
PLAIN = "external:http:legacy.example:80"
PARTNER = "external:https:partner.example:443"
HOOKS = "external:https:hooks.example.net:443"


def cli(*a):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *a], cwd=ROOT, capture_output=True, text=True)


def _index(tmp_path, name):
    db = tmp_path / f"{name.replace('/', '-')}.db"
    index_project(FX / name, db, name.replace("/", "-"))
    return GraphStore(db), db


def _ext(st):
    return {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='external'")}


def _ct(st):
    return [(r["src"], r["dst"], json.loads(r["attrs"] or "{}")) for r in st.q(
        "SELECT src, dst, attrs FROM edges WHERE kind='CONNECTS_TO'")]


def _creds(st):
    return {(r["src"], r["dst"]) for r in st.q("SELECT src, dst FROM edges WHERE kind='CREDENTIAL_FROM'")}


def _http(st):
    return [json.loads(r["attrs"] or "{}") | {"id": r["id"]} for r in st.q("SELECT id, attrs FROM nodes WHERE kind='http'")]


def _assert_hosts(st, stripe_caller, plain_caller):
    e, ct = _ext(st), _ct(st)
    assert STRIPE in e and PLAIN in e
    assert e[STRIPE]["protocol"] == "https" and e[STRIPE]["tls"] is True
    assert e[PLAIN]["protocol"] == "http" and e[PLAIN]["tls"] is False
    assert e[PLAIN].get("plaintext") is True
    assert any(stripe_caller in s and d == STRIPE for s, d, _a in ct)
    assert any(plain_caller in s and d == PLAIN for s, d, _a in ct)
    op = next(a for s, d, a in ct if d == STRIPE and stripe_caller in s)
    assert op["via"] == "http" and "GET" in (op.get("op") or "")
    http = _http(st)
    stripe = next(a for a in http if (a.get("origin") or "").startswith("https://api.stripe.com"))
    assert stripe.get("origin_kind") == "other"
    assert match_endpoint("GET", "/v1/charges",
                          [{"id": "route:GET /v1/charges", "method": "GET", "uri": "/v1/charges",
                            "uris": [("literal", "/v1/charges")]}],
                          "other", stripe.get("origin"))["matched"] == []
    return e, ct


def test_http_hosts_python(tmp_path):
    st, db = _index(tmp_path, "http42/py")
    e, ct = _assert_hosts(st, "ping_stripe", "ping_plain")
    assert PARTNER in e
    own = [a for a in _http(st) if a.get("origin_kind") == "env" and "API_URL" in str(a.get("base") or a.get("origin"))]
    assert own, "own API env base stays a client endpoint"
    assert not any("bookstore.example" in k or k.endswith("env:API_URL") for k in e)
    creds = _creds(st)
    assert (STRIPE, "env:STRIPE_SECRET_KEY") in creds
    assert e[HOOKS]["credential_literal"] is True
    r = cli("external", "--db", str(db), "--host", "api.stripe.com")
    assert r.returncode == 0 and STRIPE in r.stdout and PLAIN not in r.stdout
    r = cli("external", "--db", str(db), "--protocol", "https")
    assert STRIPE in r.stdout and PLAIN not in r.stdout


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_http_hosts_php(tmp_path):
    st, _db = _index(tmp_path, "http42/php")
    e, _ct = _assert_hosts(st, "pingStripe", "pingPlain")
    assert PARTNER in e
    assert not any("bookstore.example" in k or k.endswith("env:API_URL") for k in e)


def test_http_hosts_ts(tmp_path):
    st, db = _index(tmp_path, "http42/ts")
    e, _ct = _assert_hosts(st, "pingStripe", "pingPlain")
    assert PARTNER in e
    assert not any("bookstore.example" in k or k.endswith("env:API_URL") for k in e)
    creds = _creds(st)
    assert (STRIPE, "env:STRIPE_SECRET_KEY") in creds
    from cg_code_graph import mcp_server
    prev = mcp_server._st
    mcp_server._st = lambda: st  # noqa: ARG005
    try:
        out = str(mcp_server.external_systems(protocol="https", host="api.stripe.com"))
    finally:
        mcp_server._st = prev
    assert STRIPE in out and PLAIN not in out
    callers = {c["name"] for c in impact(st, STRIPE)["callers"]}
    assert "pingStripe" in callers
    js = json.loads(cli("external", "--db", str(db), "--json", "--host", "legacy.example").stdout)
    assert [s["id"] for s in js["systems"]] == [PLAIN]


@pytest.mark.skipif(not shutil.which("dart"), reason="dart SDK not installed")
def test_http_hosts_dart(tmp_path):
    st, _db = _index(tmp_path, "http42/dart")
    _assert_hosts(st, "pingStripe", "pingPlain")


def test_http_hosts_kotlin(tmp_path):
    st, _db = _index(tmp_path, "http42/kt")
    _assert_hosts(st, "pingStripe", "pingPlain")


def test_http_hosts_swift(tmp_path):
    st, _db = _index(tmp_path, "http42/swift")
    _assert_hosts(st, "pingStripe", "pingPlain")


def test_http_hosts_rust(tmp_path):
    st, _db = _index(tmp_path, "http42/rs")
    e, _ct = _assert_hosts(st, "ping_stripe", "ping_plain")
    assert PARTNER in e or "external:https:env:PARTNER_URL" in e


def test_sdk_rust(tmp_path):
    st, db = _index(tmp_path, "sdk42-rs")
    e, ct, creds = _ext(st), _ct(st), _creds(st)
    assert e["external:s3:media"]["auth"] == "ambient"
    assert "external:s3:env:BUCKET" in e
    assert "external:aws:sqs:env:QUEUE_URL" in e
    assert "external:aws:secretsmanager:prod/db" in e
    assert "external:llm:openai" in e
    up = next(a for s, d, a in ct if d == "external:s3:media")
    assert "put_object" in up["op"]
    assert ("external:s3:env:BUCKET", "env:AWS_ACCESS_KEY_ID") in creds
    assert "external:s3:media" in {s["id"] for s in external(st, protocol="s3")["systems"]}
    r = cli("external", "--db", str(db), "--protocol", "s3")
    assert "external:s3:media" in r.stdout


def test_sdk_kotlin(tmp_path):
    st, _db = _index(tmp_path, "sdk42-kt")
    e, ct = _ext(st), _ct(st)
    assert "external:s3:media" in e
    assert "external:s3:env:BUCKET" in e
    assert "external:gcp:fcm" in e
    assert any(d == "external:s3:media" for _s, d, _a in ct)


def test_sdk_swift(tmp_path):
    st, _db = _index(tmp_path, "sdk42-swift")
    e = _ext(st)
    assert "external:s3:media" in e
    assert "external:s3:env:BUCKET" in e
    assert "external:gcp:fcm" in e


@pytest.mark.skipif(not shutil.which("dart"), reason="dart SDK not installed")
def test_sdk_dart(tmp_path):
    st, _db = _index(tmp_path, "sdk42-dart")
    e = _ext(st)
    assert "external:gcs:media" in e or "external:gcs:env:GCS_BUCKET" in e
    assert "external:gcp:fcm" in e
    assert "external:gcp:firestore:orders" in e


def test_ssrf_plain_http_marked(tmp_path):
    st, db = _index(tmp_path, "http42-ssrf")
    e = _ext(st)
    assert PLAIN in e and e[PLAIN]["tls"] is False
    rows = list(st.q("SELECT src, dst, attrs FROM edges WHERE kind IN ('HTTP_CALLS','CONNECTS_TO')"))
    marked = [json.loads(r["attrs"] or "{}") for r in rows if json.loads(r["attrs"] or "{}").get("url_from_input")]
    assert marked, "outbound URL from request.args is marked url_from_input"
    assert any((m["url_from_input"] or {}).get("part") in ("url", "host") for m in marked)
    text = cli("external", "--db", str(db), "--protocol", "http")
    assert PLAIN in text.stdout


def test_link_own_api_unbroken(tmp_path):
    api_db, web_db, linked = tmp_path / "api.db", tmp_path / "web.db", tmp_path / "linked.db"
    index_project(FX / "link42-api", api_db, "api")
    index_project(FX / "link42-web", web_db, "web")
    web = GraphStore(web_db)
    e = _ext(web)
    assert STRIPE in e
    assert not any("bookstore.example" in k or k.endswith("env:API_URL") for k in e)
    r = cli("link", "--backend", str(api_db), "--frontend", str(web_db), "--db", str(linked))
    assert r.returncode == 0, r.stderr
    st = GraphStore(linked)
    matches = list(st.q("SELECT src, dst FROM edges WHERE kind='MATCHES_ROUTE'"))
    assert matches, "own API client call still matches the backend route"
    assert any("books" in (row["dst"] or "") for row in matches)
    assert STRIPE in _ext(st) or any(STRIPE in (row["id"] or "") for row in st.q("SELECT id FROM nodes WHERE kind='external'"))
