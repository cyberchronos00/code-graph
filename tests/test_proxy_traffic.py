"""Read-only Burp / ZAP / Caido import into observed_route nodes (#127 b)."""
from __future__ import annotations

import base64
import json
from pathlib import Path

from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.live_web import import_into_db
from cg_code_graph.proxy_traffic import (
    TrafficError, collapse_observations, collapse_path, fetch_caido_localhost,
    parse_burp_xml, parse_caido_json, parse_har, parse_zap,
)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


BURP_XML = f"""<?xml version="1.0"?>
<items>
  <item>
    <url>https://shop.test/api/users/42?verbose=1</url>
    <method>GET</method>
    <status>200</status>
    <request base64="true">{_b64("GET /api/users/42?verbose=1 HTTP/1.1\r\nHost: shop.test\r\n\r\n")}</request>
    <response base64="true">{_b64("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{}")}</response>
  </item>
  <item>
    <url>https://shop.test/api/users/99?verbose=1</url>
    <method>GET</method>
    <status>200</status>
    <request base64="true">{_b64("GET /api/users/99?verbose=1 HTTP/1.1\r\nHost: shop.test\r\n\r\n")}</request>
    <response base64="true">{_b64("HTTP/1.1 200 OK\r\n\r\n")}</response>
  </item>
  <item>
    <url>https://shop.test/api/orders/550e8400-e29b-41d4-a716-446655440000</url>
    <method>POST</method>
    <status>201</status>
    <request base64="true">{_b64('POST /api/orders/550e8400-e29b-41d4-a716-446655440000 HTTP/1.1\r\nHost: shop.test\r\nContent-Type: application/json\r\n\r\n{"sku":"x","qty":1}')}</request>
    <response base64="true">{_b64("HTTP/1.1 201 Created\r\n\r\n")}</response>
  </item>
  <item>
    <url>https://shop.test/api/admin/metrics</url>
    <method>GET</method>
    <status>403</status>
    <request base64="true">{_b64("GET /api/admin/metrics HTTP/1.1\r\nHost: shop.test\r\n\r\n")}</request>
    <response base64="true">{_b64("HTTP/1.1 403 Forbidden\r\n\r\n")}</response>
  </item>
</items>
"""

ZAP_HAR = {
    "log": {
        "entries": [
            {"request": {"method": "GET", "url": "https://shop.test/api/books/7?q=rust",
                         "queryString": [{"name": "q", "value": "rust"}]},
             "response": {"status": 200}},
            {"request": {"method": "GET", "url": "https://shop.test/api/books/8?q=go",
                         "queryString": [{"name": "q", "value": "go"}]},
             "response": {"status": 200}},
            {"request": {"method": "DELETE", "url": "https://shop.test/api/books/8"},
             "response": {"status": 204}},
        ]
    }
}

CAIDO_JSON = {
    "requests": [
        {"method": "GET", "url": "https://shop.test/api/health", "status": 200},
        {"method": "POST", "host": "shop.test", "path": "/api/login", "status": 200,
         "body": "{\"user\":\"a\",\"pass\":\"b\"}"},
        {"method": "GET", "url": "https://shop.test/rest/products/aaaaaaaaaaaaaaaa", "status": 200},
    ]
}


def test_collapse_numeric_uuid_hex():
    assert collapse_path("/api/users/42") == "/api/users/{id}"
    assert collapse_path("/api/orders/550e8400-e29b-41d4-a716-446655440000") == "/api/orders/{id}"
    assert collapse_path("/rest/products/aaaaaaaaaaaaaaaa") == "/rest/products/{id}"
    assert collapse_path("/api/health") == "/api/health"


def test_parse_burp_xml_base64_and_collapse():
    rows = parse_burp_xml(BURP_XML)
    assert len(rows) == 4
    collapsed = collapse_observations(rows)
    by = {(r["method"], r["path"]): r for r in collapsed}
    users = by[("GET", "/api/users/{id}")]
    assert users["count"] == 2
    assert users["status"] == 200
    assert "verbose" in users["query_keys"]
    assert users["source"] == "burp"
    orders = by[("POST", "/api/orders/{id}")]
    assert "sku" in orders["body_keys"] and "qty" in orders["body_keys"]
    assert ("GET", "/api/admin/metrics") in by


def test_parse_zap_har_and_api_json():
    rows = parse_har(json.dumps(ZAP_HAR), source="zap")
    collapsed = collapse_observations(rows)
    books = next(r for r in collapsed if r["path"] == "/api/books/{id}" and r["method"] == "GET")
    assert books["count"] == 2 and "q" in books["query_keys"]
    zap_api = {"messages": [{"method": "GET", "url": "https://shop.test/api/x/1", "status": 200}]}
    rows2 = parse_zap(json.dumps(zap_api))
    assert collapse_observations(rows2)[0]["path"] == "/api/x/{id}"


def test_parse_caido_json():
    rows = parse_caido_json(json.dumps(CAIDO_JSON))
    collapsed = collapse_observations(rows)
    paths = {(r["method"], r["path"]) for r in collapsed}
    assert ("GET", "/api/health") in paths
    assert ("POST", "/api/login") in paths
    login = next(r for r in collapsed if r["path"] == "/api/login")
    assert "user" in login["body_keys"]
    assert ("GET", "/rest/products/{id}") in paths
    assert all(r["source"] == "caido" for r in collapsed)


def test_caido_api_refuses_non_localhost():
    try:
        fetch_caido_localhost("https://shop.test/api/requests")
        assert False, "expected TrafficError"
    except TrafficError as ex:
        assert "localhost" in str(ex) or "never connects" in str(ex)


def test_import_writes_observed_route_nodes(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    (root / "package.json").write_text('{"name":"app"}', encoding="utf-8")
    (root / "jsconfig.json").write_text('{"compilerOptions":{"allowJs":true},"include":["**/*"]}', encoding="utf-8")
    (root / "app.js").write_text("export function ping() { return fetch('/api/health'); }\n", encoding="utf-8")
    db = tmp_path / "g.db"
    index_project(root, db, "app")
    export = tmp_path / "burp.xml"
    export.write_text(BURP_XML, encoding="utf-8")
    res = import_into_db(db, export, source="burp")
    assert res["requests"] == 4
    st = GraphStore(db)
    nodes = list(st.q("SELECT id, attrs FROM nodes WHERE kind='observed_route'"))
    ids = {r["id"] for r in nodes}
    assert "observed_route:GET /api/users/{id}" in ids
    attrs = json.loads(next(r["attrs"] for r in nodes if r["id"] == "observed_route:GET /api/users/{id}"))
    assert attrs["source"] == "burp" and attrs["count"] == 2
    assert "verbose" in attrs["query_keys"]
