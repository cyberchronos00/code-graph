"""Link observed routes to rebuilt frontend call sites (#127 c, e) and MCP tools."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from cg_code_graph.client_flows import record_flows
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.live_web import import_into_db, live_web_report, observed_report
from cg_code_graph.sourcemaps import rebuild

ROOT = Path(__file__).resolve().parents[1]

APP = """\
export async function loadUser(id) {
  return fetch('/api/users/' + id);
}
export async function listBooks() {
  return fetch('/api/books');
}
"""

MAP = {
    "version": 3, "file": "app.js",
    "sources": ["webpack://shop/./src/api.ts"],
    "sourcesContent": [APP],
    "names": [], "mappings": "AAAA",
}

BURP = """<?xml version="1.0"?>
<items>
  <item>
    <url>https://shop.test/api/users/42</url>
    <method>GET</method>
    <status>200</status>
    <request base64="false">GET /api/users/42 HTTP/1.1
Host: shop.test

</request>
    <response base64="false">HTTP/1.1 200 OK

</response>
  </item>
  <item>
    <url>https://shop.test/api/admin/metrics</url>
    <method>GET</method>
    <status>403</status>
    <request base64="false">GET /api/admin/metrics HTTP/1.1
Host: shop.test

</request>
    <response base64="false">HTTP/1.1 403 Forbidden

</response>
  </item>
</items>
"""


def _pipeline(tmp_path: Path):
    bundles = tmp_path / "bundles"
    bundles.mkdir()
    (bundles / "app.js").write_text("console.log(1)\n//# sourceMappingURL=app.js.map\n", encoding="utf-8")
    (bundles / "app.js.map").write_text(json.dumps(MAP), encoding="utf-8")
    rebuilt = tmp_path / "rebuilt"
    rebuild([str(bundles / "app.js")], rebuilt)
    db = tmp_path / "web.db"
    index_project(rebuilt, db, "rebuilt")
    record_flows(db, rebuilt)
    export = tmp_path / "burp.xml"
    export.write_text(BURP, encoding="utf-8")
    import_into_db(db, export, source="burp")
    return db, rebuilt


def test_link_observed_unlinked_and_unobserved(tmp_path):
    db, _ = _pipeline(tmp_path)
    st = GraphStore(db)
    report = observed_report(st)
    linked_names = {r["name"] for r in report["linked"]}
    unlinked_names = {r["name"] for r in report["observed_unlinked"]}
    unobs = {r["id"] for r in report["unobserved_client"]}
    assert any("GET /api/users/" in n for n in linked_names) or report["counts"]["linked"] >= 1
    assert any("admin/metrics" in n for n in unlinked_names)
    # listBooks hits /api/books which the proxy export never saw
    assert any("/api/books" in i for i in unobs) or report["counts"]["unobserved_client"] >= 1
    users = next(r for r in report["linked"] if "users" in r["name"])
    assert users["links"]
    assert users["links"][0]["calls"]


def test_live_web_report_and_cli_json(tmp_path):
    db, _ = _pipeline(tmp_path)
    st = GraphStore(db)
    report = live_web_report(st)
    assert "observed" in report and "flows" in report
    proc = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "observed-routes", "--db", str(db), "--json"],
        cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert "observed_unlinked" in data
    proc2 = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "live-web", "--db", str(db)],
        cwd=ROOT, capture_output=True, text=True)
    assert proc2.returncode == 0, proc2.stderr
    assert "observed routes:" in proc2.stdout
    assert "authorized" in proc2.stdout.lower() or "Authorized" in proc2.stdout


def test_mcp_tools_observed_and_flows(tmp_path):
    db, rebuilt = _pipeline(tmp_path)
    from cg_code_graph import mcp_server as M
    M.STATE["db"] = str(db)
    M.STATE["root"] = str(rebuilt)
    text = M.observed_routes()
    assert "observed" in text.lower() or "linked" in text.lower()
    flows = M.client_flows()
    assert "client flows" in flows
    live = M.live_web()
    assert "observed routes:" in live
