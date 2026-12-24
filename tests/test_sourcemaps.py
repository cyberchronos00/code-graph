"""Rebuild sources from JS bundles and source maps (#127 a)."""
from __future__ import annotations

import base64
import json
import sqlite3
from pathlib import Path

from cg_code_graph.indexer import index_project
from cg_code_graph.sourcemaps import (
    SourceMapError, decode_inline_map, find_mapping_url, mark_minified_nodes,
    normalize_source_path, rebuild, safe_output_path,
)


APP_TS = """\
export async function loadUser(id: string) {
  const res = await fetch('/api/users/' + id);
  return res.json();
}
export function unusedAdmin() {
  return fetch('/api/admin/stats');
}
"""

SHARED_TS = "export const VERSION = '1';\n"

VENDOR_TS = "export function lodashClone(x) { return x; }\n"


def _map(sources, contents, file="app.js"):
    return {
        "version": 3, "file": file, "sources": sources, "sourcesContent": contents,
        "names": [], "mappings": "AAAA",
    }


def _write_bundle(dir: Path, name: str, body: str, map_obj: dict | None, inline: bool = False) -> Path:
    js = dir / name
    if map_obj is None:
        js.write_text(body + "\n", encoding="utf-8")
        return js
    if inline:
        raw = json.dumps(map_obj).encode("utf-8")
        url = "data:application/json;base64," + base64.b64encode(raw).decode("ascii")
        js.write_text(body + f"\n//# sourceMappingURL={url}\n", encoding="utf-8")
    else:
        map_path = dir / (name + ".map")
        map_path.write_text(json.dumps(map_obj), encoding="utf-8")
        js.write_text(body + f"\n//# sourceMappingURL={name}.map\n", encoding="utf-8")
    return js


def test_normalize_webpack_tilde_absolute_and_traversal():
    assert normalize_source_path("webpack://shop/./src/app.ts") == "src/app.ts"
    assert normalize_source_path("webpack://app/./src/main.ts") == "src/main.ts"
    assert normalize_source_path("webpack:///./src/pages/home.ts") == "src/pages/home.ts"
    assert normalize_source_path("~/src/util.ts") == "src/util.ts"
    assert normalize_source_path("/abs/proj/src/a.ts") == "abs/proj/src/a.ts" or \
        normalize_source_path("/src/a.ts") == "src/a.ts"
    assert normalize_source_path("webpack://shop/./node_modules/lodash/clone.ts") is None
    assert normalize_source_path("webpack://shop/./node_modules/lodash/clone.ts", include_vendor=True)
    assert normalize_source_path("../etc/passwd") is None
    assert normalize_source_path("src/../../etc/passwd") is None


def test_safe_output_path_refuses_escape(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    safe_output_path(root, "src/app.ts")
    try:
        safe_output_path(root, "../outside.ts")
        assert False, "expected SourceMapError"
    except SourceMapError:
        pass


def test_rebuild_multi_chunk_webpack_dedupe_vendor_manifest(tmp_path):
    bundles = tmp_path / "bundles"
    bundles.mkdir()
    shared = SHARED_TS
    _write_bundle(bundles, "chunk-a.js", "console.log('a')", _map(
        ["webpack://shop/./src/app.ts", "webpack://shop/./src/shared.ts",
         "webpack://shop/./node_modules/lodash/clone.ts"],
        [APP_TS, shared, VENDOR_TS], "chunk-a.js"))
    _write_bundle(bundles, "chunk-b.js", "console.log('b')", _map(
        ["webpack://shop/./src/shared.ts", "~/src/extra.ts"],
        [shared, "export const EXTRA = 2;\n"], "chunk-b.js"))
    out = tmp_path / "rebuilt"
    manifest = rebuild([str(bundles / "chunk-a.js"), str(bundles / "chunk-b.js")], out)
    assert (out / "src" / "app.ts").read_text(encoding="utf-8") == APP_TS
    assert (out / "src" / "shared.ts").read_text(encoding="utf-8") == shared
    assert (out / "src" / "extra.ts").is_file()
    assert not (out / "node_modules").exists()
    assert (out / "manifest.json").is_file()
    files = manifest["files"]
    assert any(f.get("original", "").endswith("src/app.ts") and f["output"] == "src/app.ts" for f in files)
    assert any(f.get("deduped") and f["output"] == "src/shared.ts" for f in files)
    assert any(s.get("reason", "").startswith("vendor") for s in manifest["skipped"])
    for row in files:
        assert "sha256" in row and "bundle" in row and "output" in row
    # path traversal source is skipped
    evil = tmp_path / "evil.js"
    _write_bundle(tmp_path, "evil.js", "x", _map(["../../outside.ts"], ["pwned"], "evil.js"))
    man2 = rebuild([str(tmp_path / "evil.js")], tmp_path / "rebuilt2")
    assert not (tmp_path / "outside.ts").exists()
    assert any("traversal" in (s.get("reason") or "") or s.get("original") == "../../outside.ts"
               for s in man2["skipped"])


def test_inline_data_url_map(tmp_path):
    bundles = tmp_path / "b"
    bundles.mkdir()
    _write_bundle(bundles, "app.js", "console.log(1)", _map(
        ["webpack://app/./src/main.ts"], ["export const n = 1;\n"], "app.js"), inline=True)
    text = (bundles / "app.js").read_text(encoding="utf-8")
    spec = find_mapping_url(text)
    assert spec and spec.startswith("data:")
    assert decode_inline_map(spec)["sources"] == ["webpack://app/./src/main.ts"]
    out = tmp_path / "out"
    rebuild([str(bundles / "app.js")], out)
    written = list(out.rglob("main.ts"))
    assert written, list(out.rglob("*"))
    assert written[0].read_text(encoding="utf-8") == "export const n = 1;\n"


def test_minified_fallback_and_attrs(tmp_path):
    js = tmp_path / "app.min.js"
    js.write_text("fetch('/api/users/1');fetch('/api/health');\n", encoding="utf-8")
    out = tmp_path / "rebuilt"
    manifest = rebuild([str(js)], out)
    assert manifest["minified"]
    copied = out / manifest["minified"][0]
    assert copied.is_file()
    assert not copied.name.endswith(".min.js")
    db = tmp_path / "web.db"
    index_project(out, db, "rebuilt")
    n = mark_minified_nodes(db, manifest["minified"])
    con = sqlite3.connect(db)
    rows = list(con.execute("SELECT attrs FROM nodes WHERE file=?", (manifest["minified"][0],)))
    assert rows, "minified bundle should be indexed"
    assert n >= 1
    assert any(json.loads(r[0] or "{}").get("minified") is True for r in rows)


def test_include_vendor_keeps_node_modules(tmp_path):
    bundles = tmp_path / "b"
    bundles.mkdir()
    _write_bundle(bundles, "app.js", "x", _map(
        ["webpack://shop/./node_modules/lodash/clone.ts"], [VENDOR_TS], "app.js"))
    out = tmp_path / "out"
    rebuild([str(bundles / "app.js")], out, include_vendor=True)
    assert (out / "node_modules" / "lodash" / "clone.ts").is_file()


def test_url_without_fetch_is_refused():
    try:
        rebuild(["https://example.invalid/app.js"], "/tmp/cg-no-fetch")
        assert False, "expected SourceMapError"
    except SourceMapError as ex:
        assert "--fetch" in str(ex)
