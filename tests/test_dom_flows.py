"""Client-side source-to-sink paths (#127 d), including negative (safe) cases."""
from __future__ import annotations

from pathlib import Path

from cg_code_graph.client_flows import client_flows, record_flows, scan_text, scan_tree
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project


XSS = """\
export function renderHash() {
  const raw = location.hash;
  document.getElementById('out').innerHTML = raw;
}
"""

REDIRECT = """\
export function go() {
  const next = new URLSearchParams(location.search).get('next');
  location.href = next;
}
"""

FETCH = """\
export function load() {
  const u = location.hash.slice(1);
  return fetch(u);
}
"""

SAFE = """\
export function safeHash() {
  const raw = location.hash;
  document.getElementById('out').textContent = raw;
}
export function safeHtml() {
  const raw = location.hash;
  document.getElementById('out').innerHTML = DOMPurify.sanitize(raw);
}
export function safeNav() {
  location.href = '/home';
}
export function safeFetch() {
  return fetch('/api/books');
}
export function safeFetchDouble() {
  return fetch("/api/books");
}
export function timerFn() {
  setTimeout(function () { console.log(1); }, 10);
}
"""


def test_dom_xss_exact_or_resolved():
    row = scan_text(XSS, "src/xss.ts")
    cats = {f["category"] for f in row["flows"]}
    assert "dom-xss" in cats
    fl = next(f for f in row["flows"] if f["category"] == "dom-xss")
    assert fl["confidence"] in ("exact", "resolved")
    assert fl["sink"]["kind"] == "innerHTML"
    assert "src/xss.ts:" in fl["evidence"]


def test_open_redirect_and_tainted_fetch():
    redir = scan_text(REDIRECT, "src/nav.ts")
    assert any(f["category"] == "open-redirect" for f in redir["flows"])
    fetched = scan_text(FETCH, "src/fetch.ts")
    assert any(f["category"] == "tainted-fetch" for f in fetched["flows"])


def test_safe_cases_are_not_reported():
    row = scan_text(SAFE, "src/safe.ts")
    assert row["flows"] == []


def test_record_and_query(tmp_path):
    root = tmp_path / "app"
    (root / "src").mkdir(parents=True)
    (root / "package.json").write_text('{"name":"app"}', encoding="utf-8")
    (root / "tsconfig.json").write_text(
        '{"compilerOptions":{"allowJs":true,"strict":false},"include":["**/*"]}', encoding="utf-8")
    (root / "src" / "xss.ts").write_text(XSS, encoding="utf-8")
    (root / "src" / "safe.ts").write_text(SAFE, encoding="utf-8")
    db = tmp_path / "g.db"
    index_project(root, db, "app")
    record_flows(db, root)
    st = GraphStore(db)
    data = client_flows(st, category="dom-xss")
    assert data["counts"]["dom-xss"] >= 1
    assert all(f["category"] == "dom-xss" for f in data["flows"])
    tree = scan_tree(root)
    assert any(f["category"] == "dom-xss" for f in tree["flows"])
    assert not any(f["file"].endswith("safe.ts") for f in tree["flows"])


def test_minified_one_liner():
    text = "var x=location.hash;el.innerHTML=x;"
    row = scan_text(text, "minified/app.js")
    assert any(f["category"] == "dom-xss" for f in row["flows"])
