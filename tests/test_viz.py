"""Visual view (cg_code_graph/viz): subgraph projection + HTTP server smoke test + static export, on the sample apps."""
import json
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.viz import graph as G  # noqa: E402
from cg_code_graph.viz.server import App, make_handler, export_html  # noqa: E402
from sample import build, EXTRACTOR_DEPS, PLANS, needs_php  # noqa: E402


@needs_php
def test_subgraph_is_union_of_evidence_paths():
    st = GraphStore(build()["api"])
    g = G.build(st, "downstream", ["ReportController::top"], sinks=["table", "column"])
    ids = {n["id"] for n in g["nodes"]}
    assert "column:orders.placed_at" in ids
    assert all(e["at"] and e["confidence"] in ("exact", "resolved", "heuristic") for e in g["edges"])
    assert all(e["src"] in ids and e["dst"] in ids for e in g["edges"])
    grp = {n["id"]: n["group"] for n in g["nodes"]}
    assert grp["column:orders.placed_at"] == "table:orders"   # columns fold into their table
    p = G.build(st, "path", ["ReportController::top", "SalesReportService::build", "table:orders"])
    assert [e["kind"] for e in p["edges"]][:2] == ["CALLS", "CALLS"] and p["meta"]["targets"][0].startswith("column:orders.")


@needs_php
def test_reaches_view_runtime_operator_gated():
    g = G.build(GraphStore(build()["api"]), "reaches", ["connection:warehouse", "table:warehouse_stock"])
    assert {n["entry_kind"] for n in g["nodes"]} >= {"http_route", "artisan_command"}
    n = next(x for x in g["nodes"] if x["id"].endswith("InventoryController::index"))
    assert n["gate_status"] not in (None, "live")
    assert any(e["gated"] for e in g["edges"])


@pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")
@needs_php
def test_server_and_static_export(tmp_path):
    db = str(build()["combined"])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(db, plans=str(PLANS))))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        get = lambda p: urllib.request.urlopen(base + p).read()  # noqa: E731
        page = get("/")
        assert b"cytoscape.min.js" in page and b"layered.js" in page and b"hash.js" in page and b'rel="icon"' in page
        assert b"data:image/svg+xml" in page
        assert b'id="presets"' not in page  # starter queries live on the landing page
        assert b"wheelSensitivity" not in get("/app.js") and b"CGLayered" in get("/layered.js")
        st = json.loads(get("/api/stats"))
        assert st["nodes"] > 0 and st["entry_points"] > 0 and set(st["confidence"]) == {"exact", "resolved", "heuristic"}
        assert st["files"] >= 0 and st["symbols"] == st["nodes"]
        assert len(get("/vendor/cytoscape.min.js")) > 100_000
        g = json.loads(get("/api/graph?mode=reaches&spec=request_key:timezone"))
        assert any(n["id"].endswith("SalesReportService::build") for n in g["nodes"])
        assert json.loads(get("/api/search?q=reports&kind=page"))[0]["kind"] == "page"
        assert {p["id"] for p in json.loads(get("/api/presets"))} >= {"warehouse_reaches", "plan_preorders"}
        pg = json.loads(get("/api/graph?mode=plan&spec=preorders"))
        assert any(n.get("plan_role") == "missing" for n in pg["nodes"])
        fe_groups = [x for x in g["groups"] if x.get("side") == "fe"]
        assert fe_groups, "frontend groups are marked by side, not by a hardcoded repo name"
        with pytest.raises(urllib.error.HTTPError):
            get("/../../examples/bookstore.gates.json")
    finally:
        httpd.shutdown()
    out = export_html(db, str(tmp_path / "v.html"), "path", ["page:/reports/:id", "table:orders"])
    html = Path(out).read_text()
    assert "window.__STATIC__" in html and 'src="vendor/' not in html and 'src="layered.js"' not in html
    assert 'src="hash.js"' not in html and "CGLayered" in html and "CGHash" in html
    assert 'rel="icon"' in html and "data:image/svg+xml" in html


@needs_php
def test_stats_and_fuzzy_search():
    st = GraphStore(str(build()["api"]))
    s = G.stats(st)
    assert {"project", "indexed_at", "nodes", "edges", "files", "symbols", "node_kinds", "edge_kinds", "entry_points", "entry_kinds",
            "confidence"} <= set(s)
    assert s["symbols"] == s["nodes"] and s["files"] >= 0
    assert s["nodes"] == sum(s["node_kinds"].values()) and s["edges"] == sum(s["edge_kinds"].values())
    assert s["entry_points"] == sum(s["entry_kinds"].values()) > 0
    assert set(s["confidence"]) == {"exact", "resolved", "heuristic"} and sum(s["confidence"].values()) == s["edges"]
    assert not G.search(st, "RptCtrl")
    assert any(h["name"].startswith("ReportController") for h in G.search(st, "RptCtrl", fuzzy=True))
    exact = G.search(st, "ReportController")
    assert G.search(st, "ReportController", fuzzy=True)[:len(exact)] == exact  # substring hits stay first


LAYERED = ROOT / "cg_code_graph" / "viz" / "static" / "layered.js"
NODE_CHECK = r"""
const L = require(process.argv[1])
// impact view: target at depth 0, 40 callers at depth 1 in 25 modules over 6 folders, 8 entry points at depth 2
const nodes = [{ id: 'T', kind: 'method', depth: 0, is_target: true, group: 'net', file: 'Packages/Net/Client.swift' }]
const edges = []
for (let i = 0; i < 40; i++) {
  const id = 'c' + String(i).padStart(2, '0')
  nodes.push({ id, kind: 'method', depth: 1, group: 'm' + (i % 25), file: 'Packages/F' + (i % 6) + '/m' + (i % 25) + '/x.swift',
    entry_kind: i % 10 === 0 ? 'UI page' : null })
  edges.push({ src: id, dst: 'T' })
}
for (let i = 0; i < 8; i++) { nodes.push({ id: 'e' + i, kind: 'class', depth: 2, group: 'app', file: 'App/e.swift', entry_kind: 'main' }); edges.push({ src: 'e' + i, dst: 'c0' + i }) }
const data = { meta: { mode: 'impact' }, nodes, edges }
const b = L.build(data)
const top = b.units.filter((u) => !u.lane)
const clusters = b.units.filter((u) => u.type === 'cluster')
const covered = clusters.reduce((a, u) => a + u.count, 0) + b.units.filter((u) => u.type === 'node').length
const repOk = nodes.every((n) => b.rep.has(n.id)) && clusters.every((u) => u.members.every((m) => b.rep.get(m) === u.id))
const xs = [...new Set(top.map((u) => b.pos.get(u.id).x))].sort((a, c) => a - c)
const c = clusters.slice().sort((a, d) => d.count - a.count)[0]
const o = L.build(data, { open: new Map([[c.id, 20]]) })
let moved = 0
for (const u of top) { const p = b.pos.get(u.id); const q = o.pos.get(u.id); moved = Math.max(moved, Math.hypot(p.x - q.x, p.y - q.y)) }
const lane = o.units.filter((u) => u.lane === c.id)
console.log(JSON.stringify({ n: nodes.length, covered, repOk, top: top.length, clusters: clusters.length,
  entries: clusters.reduce((a, u) => a + u.entries, 0), layers: xs.length, targetLeft: b.pos.get('T').x === xs[0],
  bands: (b.bands || []).map((x) => x.label),
  moved, lane: lane.length, opened: c.count, again: JSON.stringify([...L.build(data).pos]) === JSON.stringify([...b.pos]) }))
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_layered_clusters_and_lanes():
    out = subprocess.run(["node", "-e", NODE_CHECK, str(LAYERED)], capture_output=True, text=True, check=True).stdout
    r = json.loads(out)
    assert r["covered"] == r["n"] and r["repOk"], r                  # cluster counts equal the underlying nodes
    assert r["top"] <= 20 and r["clusters"] >= 2, r                   # 49 nodes fold into a few counted clusters
    assert r["entries"] == 4, r                                       # entry points counted inside the clusters
    assert r["layers"] == 3 and r["targetLeft"], r                   # one column per depth, target on the left
    assert r["bands"][:3] == ["Target", "Direct (1)", "Indirect (2)"], r
    assert r["moved"] < 40 and r["lane"] == min(20, r["opened"]), r   # expanding keeps everything else in place
    assert r["again"], r                                              # deterministic


APP_JS = ROOT / "cg_code_graph" / "viz" / "static" / "app.js"


def _lum(h: str) -> float:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _style_colours() -> tuple[dict, list, list]:
    """Constants, edge / border colours and text colours of the Cytoscape style table in app.js (written in light
    colours as c('#hex'); the dark theme maps each through DARK)."""
    import re
    src = APP_JS.read_text()
    const = dict(re.findall(r"const (CANVAS|MODULE_FILL|GATED|PARTGATED) = '(#[0-9a-fA-F]{3,6})'", src))
    conf = {c: (col, w, st) for c, col, w, st in re.findall(
        r"(exact|resolved|heuristic): \{ color: '(#[0-9a-fA-F]{6})', width: ([\d.]+), style: '(\w+)' \}", src)}
    dark_src = src[src.index("const DARK = {"):]
    dark = dict(re.findall(r"'(#[0-9a-fA-F]{3,6})': '(#[0-9a-fA-F]{3,6})'", dark_src[:dark_src.index("}")]))
    fam_src = src[src.index("const FAMILY = {"):]
    family = dict(re.findall(r"(\w+): '(#[0-9a-fA-F]{6})'", fam_src[:fam_src.index("}")]))
    style = src[src.index("const makeStyle = () => ["):]
    style = style[:style.index("\n  ]\n")]
    lines = re.findall(r"'((?:mid-)?(?:target-arrow|line|border)-color)': c\('(#[0-9a-fA-F]{3,6})'\)", style)
    proto_src = src[src.index("const PROTO_EDGE = {"):]
    proto = dict(re.findall(r"['\"]?([\w-]+)['\"]?: '(#[0-9a-fA-F]{6})'", proto_src[:proto_src.index("}")]))
    fb_src = src[src.index("const PROTO_FALLBACK = ["):]
    proto.update({f"fallback {i}": c for i, c in enumerate(re.findall(r"'(#[0-9a-fA-F]{6})'", fb_src[:fb_src.index("]")]))})
    lines += [("conf " + c, v[0]) for c, v in conf.items()] + [(k, const[k]) for k in ("GATED", "PARTGATED")]
    lines += [("proto " + k, v) for k, v in proto.items()]
    texts = re.findall(r"[{ ,]color: c\('(#[0-9a-fA-F]{3,6})'\)", style)
    return {"const": const, "conf": conf, "dark": dark, "family": family}, lines, texts


def _theme_tokens() -> dict:
    import re
    src = APP_JS.read_text()
    block = src[src.index("const THEME = {"):]
    block = block[:block.index("}\n  const FAMILY")]
    themes = {}
    for name in ("light", "dark"):
        chunk = block[block.index(name + ":"):]
        themes[name] = dict(re.findall(r"(\w+): '(#[0-9a-fA-F]{6})'", chunk[:chunk.index("}")]))
    return themes


def test_edge_and_border_contrast():
    """#82: WCAG AA in both themes — text >= 4.5:1, non-text (edges, borders, node fills) >= 3:1."""
    meta, lines, texts = _style_colours()
    themes = _theme_tokens()
    assert set(themes) == {"light", "dark"}
    assert set(meta["conf"]) == {"exact", "resolved", "heuristic"} and len(meta["family"]) == 8
    bad = []
    for name, tok in themes.items():
        canvas, surface = tok["canvas"], tok["surface"]
        for key in ("text", "muted"):
            if _contrast(tok[key], canvas) < 4.5:
                bad.append((name, key, tok[key], round(_contrast(tok[key], canvas), 2)))
            if _contrast(tok[key], surface) < 4.5:
                bad.append((name, key + "/surface", tok[key], round(_contrast(tok[key], surface), 2)))
        for key in ("edge", "border", "depth0", "depth1", "depth2", "entry"):
            if _contrast(tok[key], canvas) < 3:
                bad.append((name, key, tok[key], round(_contrast(tok[key], canvas), 2)))
        for k, c in meta["family"].items():
            if _contrast(c, canvas) < 3:
                bad.append((name, "family " + k, c, round(_contrast(c, canvas), 2)))
        for k, (col, _w, _st) in meta["conf"].items():
            mapped = col if name == "light" else meta["dark"].get(col, col)
            if _contrast(mapped, canvas) < 3:
                bad.append((name, "conf " + k, mapped, round(_contrast(mapped, canvas), 2)))
    assert not bad, bad
    assert len({v[2] for v in meta["conf"].values()}) == 3
    assert float(meta["conf"]["exact"][1]) > float(meta["conf"]["heuristic"][1])


NODE_BUDGET = r"""
const L = require(process.argv[1])
// nine layers (depth 0..8), six of them wide: unbounded per-layer folding gave 46 top-level items
const nodes = [{ id: 'T', kind: 'method', depth: 0, is_target: true, group: 'net', file: 'Net/Client.swift' }]
const edges = []
const widths = [1, 6, 9, 19, 59, 93, 79, 1]
widths.forEach((w, i) => { for (let j = 0; j < w; j++) {
  const id = `d${i + 1}_${j}`
  nodes.push({ id, kind: 'method', depth: i + 1, group: 'm' + (j % 31), file: `Pkg${j % 9}/m${j % 31}/x.swift` })
  edges.push({ src: id, dst: i ? `d${i}_0` : 'T' })
} })
const data = { meta: { mode: 'impact' }, nodes, edges }
const top = (o) => L.build(data, o).units.filter((u) => !u.lane)
const b = L.build(data, {})
console.log(JSON.stringify({ top: top({}).length, unbounded: top({ maxItems: 1e9 }).length, flat: top({ flat: true }).length,
  covered: nodes.every((n) => b.rep.has(n.id)), single: top({}).filter((u) => u.type === 'cluster' && u.count === 1).length,
  target: top({}).some((u) => u.id === 'T'),
  gapClosed: L.build(data, { fitWidth: 1600 }).gap, gapWide: L.build(data, {}).gap,
  gapOpen: L.build(data, { fitWidth: 1600, open: new Map([[b.units.find((u) => u.type === 'cluster').id, 20]]) }).gap,
  floor: L.MIN_GAP_CLUSTER, full: L.GAP_X }))
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_layered_total_item_budget():
    """#82 item 6 / 15: the folded layers share one budget of top-level items (30), so a deep impact view stays
    readable; every node is still represented and the target stays a node of its own."""
    out = subprocess.run(["node", "-e", NODE_BUDGET, str(LAYERED)], capture_output=True, text=True, check=True).stdout
    r = json.loads(out)
    assert r["unbounded"] > 40 and r["top"] <= 30, r
    assert r["covered"] and r["single"] == 0 and r["target"] and r["flat"] == 268, r
    # with every cluster closed the nine layers narrow to fit the canvas width, so the first fit shows every column
    # (IceCubesApp screenshots cut the leftmost one off); an open cluster's member lane needs the full gap
    assert r["floor"] <= r["gapClosed"] < r["full"] and 8 * r["gapClosed"] + 140 <= 1600, r
    assert r["gapWide"] == r["full"] and r["gapOpen"] == r["full"], r


HASH_JS = ROOT / "cg_code_graph" / "viz" / "static" / "hash.js"
INDEX_HTML = ROOT / "cg_code_graph" / "viz" / "static" / "index.html"


def _tiny_db(path: Path) -> str:
    from cg_code_graph.core.model import Edge, Node
    st = GraphStore.create(path)
    st.write(
        [Node("method:A.caller", "method", "caller", fqn="A.caller", file="auth/a.py", line=1, module="auth", lang="python", entry_kind="http_route"),
         Node("method:A.target", "method", "target", fqn="A.target", file="auth/b.py", line=2, module="auth", lang="python"),
         Node("method:B.one", "method", "one", fqn="B.one", file="billing/c.py", line=3, module="billing", lang="python")],
        [Edge("method:A.caller", "method:A.target", "CALLS", file="auth/a.py", line=4, confidence="exact")])
    st.db.execute("INSERT INTO files VALUES (?,?,?,?)", ("auth/a.py", 1, 1, "x"))
    st.db.execute("INSERT INTO files VALUES (?,?,?,?)", ("auth/b.py", 1, 1, "y"))
    st.set_meta(project="tiny", indexed_at="2026-01-01T00:00:00Z")
    st.db.commit()
    return str(path)


def test_stats_endpoint_shape(tmp_path):
    db = _tiny_db(tmp_path / "tiny.db")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(db, plans=str(tmp_path))))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/api/stats").read())
    finally:
        httpd.shutdown()
    assert {"project", "indexed_at", "nodes", "edges", "files", "symbols", "node_kinds", "edge_kinds",
            "entry_points", "entry_kinds", "confidence"} <= set(st)
    assert st["nodes"] == 3 and st["symbols"] == 3 and st["files"] == 2 and st["edges"] == 1
    assert st["entry_points"] == 1 and set(st["confidence"]) == {"exact", "resolved", "heuristic"}
    # existing graph / search / presets stay available
    g = G.build(GraphStore(db), "impact", ["A.target"])
    assert any(n["id"] == "method:A.target" and n.get("is_target") for n in g["nodes"])


def test_favicon_and_no_wheel_sensitivity():
    html = INDEX_HTML.read_text()
    js = APP_JS.read_text()
    assert 'rel="icon"' in html and "data:image/svg+xml" in html
    assert "wheelSensitivity" not in js
    assert 'id="presets"' not in html
    assert "Explore" in html and "Impact" in html and "Path" in html


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_hash_round_trip():
    script = r"""
const H = require(process.argv[1])
const src = '#mode=impact&spec=A.target&depth=3&layout=layered&theme=dark&select=method%3AA.target&expand=C%3A1%3Aauth'
const once = H.roundTrip(src)
const twice = H.roundTrip(once)
const d = H.decode(once)
console.log(JSON.stringify({ once, twice, mode: d.mode, spec: d.spec, depth: d.depth, layout: d.layout, theme: d.theme,
  select: d.select, expand: d.expand }))
"""
    out = json.loads(subprocess.run(["node", "-e", script, str(HASH_JS)], capture_output=True, text=True, check=True).stdout)
    assert out["once"] == out["twice"]
    assert out["mode"] == "impact" and out["spec"] == "A.target" and out["depth"] == 3
    assert out["layout"] == "layered" and out["theme"] == "dark" and out["select"] == "method:A.target"
    assert out["expand"] == ["C:1:auth"]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_no_single_node_compounds_and_cluster_counts():
    script = r"""
const L = require(process.argv[1])
const nodes = [{ id: 'T', kind: 'method', depth: 0, is_target: true, group: 'net', file: 'Net/t.swift' }]
const edges = []
for (let i = 0; i < 14; i++) {
  nodes.push({ id: 'c'+i, kind: 'method', depth: 1, group: i < 10 ? 'auth' : ('solo'+i), file: (i < 10 ? 'auth/' : 'm'+i+'/') + 'x.swift' })
  edges.push({ src: 'c'+i, dst: 'T' })
}
nodes.push({ id: 'alone', kind: 'method', depth: 2, group: 'only', file: 'only/x.swift' })
edges.push({ src: 'alone', dst: 'c0' })
const data = { meta: { mode: 'impact' }, nodes, edges }
const b = L.build(data)
const clusters = b.units.filter((u) => u.type === 'cluster')
const boxes = L.moduleBoxes(
  [{ id: 'auth' }, { id: 'only' }, { id: 'net' }],
  nodes)
console.log(JSON.stringify({
  clusters: clusters.map((u) => ({ id: u.id, count: u.count, members: u.members.length })),
  covered: nodes.every((n) => b.rep.has(n.id)),
  singleCluster: clusters.filter((u) => u.count === 1).length,
  compounds: boxes.filter((g) => g.compound).map((g) => g.id),
  flats: boxes.filter((g) => !g.compound).map((g) => g.id),
  authCount: (boxes.find((g) => g.id === 'auth') || {}).count
}))
"""
    r = json.loads(subprocess.run(["node", "-e", script, str(LAYERED)], capture_output=True, text=True, check=True).stdout)
    assert r["covered"] and r["singleCluster"] == 0, r
    assert r["clusters"] and all(c["count"] == c["members"] and c["count"] >= 2 for c in r["clusters"]), r
    assert "auth" in r["compounds"] and r["authCount"] == 10, r
    assert "only" in r["flats"] and "net" in r["flats"], r


def test_viz_export_static_html(tmp_path):
    db = _tiny_db(tmp_path / "tiny.db")
    out = export_html(db, str(tmp_path / "v.html"), "impact", ["A.target"])
    html = Path(out).read_text()
    assert "window.__STATIC__" in html and "CGLayered" in html and "CGHash" in html
    assert 'src="app.js"' not in html and 'src="app.css"' not in html
    assert 'rel="icon"' in html and "wheelSensitivity" not in APP_JS.read_text()
    assert "method:A.target" in html or "A.target" in html


def _serve_cli(db: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "serve", "--db", str(db), "--port", "8199"],
        capture_output=True, text=True, timeout=10,
    )


def test_serve_missing_db_exits_cleanly(tmp_path):
    missing = tmp_path / "missing.db"
    result = _serve_cli(missing)
    assert result.returncode == 1
    assert "graph database not found" in result.stderr
    assert str(missing) in result.stderr
    assert "cg index" in result.stderr
    assert "Traceback" not in result.stderr
    assert "OperationalError" not in result.stderr
    assert not missing.exists()


def test_serve_invalid_db_exits_cleanly(tmp_path):
    import sqlite3

    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    result = _serve_cli(empty)
    assert result.returncode == 1
    assert "not a valid code-graph database" in result.stderr
    assert "Traceback" not in result.stderr
    assert empty.exists() and empty.stat().st_size == 0

    junk = tmp_path / "junk.db"
    junk.write_text("not sqlite", encoding="utf-8")
    result = _serve_cli(junk)
    assert result.returncode == 1
    assert "not a valid code-graph database" in result.stderr
    assert "Traceback" not in result.stderr

    bare = tmp_path / "bare.db"
    conn = sqlite3.connect(bare)
    conn.execute("CREATE TABLE unrelated(x INTEGER)")
    conn.commit()
    conn.close()
    result = _serve_cli(bare)
    assert result.returncode == 1
    assert "not a valid code-graph database" in result.stderr
    assert "meta" in result.stderr
    assert "Traceback" not in result.stderr
