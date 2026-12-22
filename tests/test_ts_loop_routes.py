"""Express / Fastify / Koa / Hono routes registered in loops over literal data (#220)."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402
from sample import EXTRACTOR_DEPS  # noqa: E402

pytestmark = pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")

PKG = '{"name":"shelf-api","private":true,"dependencies":{"express":"^4.19.0"}}'
TSCONFIG = '{"compilerOptions":{"allowJs":true,"checkJs":false,"module":"commonjs","target":"es2020"},"include":["src"]}'


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return root


def _index(tmp_path: Path, files: dict, name: str = "shelf-api"):
    root = _write(tmp_path / name, {
        "package.json": PKG,
        "tsconfig.json": TSCONFIG,
        **files,
    })
    db = tmp_path / f"{name}.db"
    index_project(root, db, name)
    return root, db


def _routes(db):
    con = sqlite3.connect(db)
    out = {}
    for nid, attrs in con.execute("SELECT id, attrs FROM nodes WHERE kind='route'"):
        a = json.loads(attrs or "{}")
        handlers = [d for (d,) in con.execute(
            "SELECT dst FROM edges WHERE src=? AND kind='ROUTES_TO'", (nid,))]
        mws = [d for (d,) in con.execute(
            "SELECT dst FROM edges WHERE src=? AND kind='USES_MIDDLEWARE'", (nid,))]
        out[nid.replace("route:", "")] = {**a, "handler_nodes": handlers, "mw_nodes": mws}
    return out


def _cov(db):
    from cg_code_graph.core.store import GraphStore
    return GraphStore(str(db)).meta()["stats"]["coverage"]


FOR_OF = r"""
const express = require('express');
const router = express.Router();

function requireShelfAuth(req, res, next) { next(); }
function listTitles(req, res) { res.json([]); }
function addTitle(req, res) { res.status(201).json({}); }

const catalogRoutes = [
  { method: 'get', path: '/titles', handler: listTitles },
  { method: 'post', path: '/titles', handler: addTitle },
];
for (const r of catalogRoutes) {
  router[r.method](r.path, requireShelfAuth, r.handler);
}

module.exports = router;
"""


def test_for_of_const_route_objects_unroll(tmp_path):
    _, db = _index(tmp_path, {"src/catalog.js": FOR_OF})
    routes = _routes(db)
    get = routes["GET /titles"]
    post = routes["POST /titles"]
    assert get["handler_nodes"] == ["function:src/catalog.js#listTitles"]
    assert post["handler_nodes"] == ["function:src/catalog.js#addTitle"]
    assert "function:src/catalog.js#requireShelfAuth" in get["mw_nodes"]
    assert "function:src/catalog.js#requireShelfAuth" in post["mw_nodes"]
    assert get["unrolled_from"]["file"] == "src/catalog.js"
    assert get["unrolled_from"]["line"] == 13
    assert get["unrolled_from"]["binding"]["r"]["method"] == "get"
    assert get["unrolled_from"]["binding"]["r"]["path"] == "/titles"
    assert get["unrolled_from"]["binding"]["r"]["handler"] == "listTitles"
    assert post["unrolled_from"]["binding"]["r"]["handler"] == "addTitle"

    from cg_code_graph import routes as R
    from cg_code_graph.core.store import GraphStore
    txt = R.render_routes(R.routes_report(GraphStore(str(db))), GraphStore(str(db)))
    assert "GET /titles  @src/catalog.js:14  (unrolled:" in txt
    assert "POST /titles  @src/catalog.js:14  (unrolled:" in txt


FOREACH_MAP = r"""
const express = require('express');
const app = express();

function ping(req, res) { res.send('pong'); }
function showLane(req, res) { res.json({ lane: req.params.lane }); }

['get', 'post'].forEach((m) => app[m]('/ping', ping));

const lanes = ['north', 'south'];
lanes.map((lane) => app.get(`/lanes/${lane}`, showLane));
lanes.map((lane) => app.get('/bins/' + lane, showLane));

module.exports = app;
"""


def test_foreach_and_map_template_and_concat_paths(tmp_path):
    _, db = _index(tmp_path, {"src/lanes.js": FOREACH_MAP})
    routes = _routes(db)
    assert routes["GET /ping"]["handler_nodes"] == ["function:src/lanes.js#ping"]
    assert routes["POST /ping"]["handler_nodes"] == ["function:src/lanes.js#ping"]
    assert routes["GET /ping"]["unrolled_from"]["binding"] == {"m": "get"}
    assert routes["POST /ping"]["unrolled_from"]["binding"] == {"m": "post"}
    assert "GET /lanes/north" in routes and "GET /lanes/south" in routes
    assert routes["GET /lanes/north"]["unrolled_from"]["binding"] == {"lane": "north"}
    assert "GET /bins/north" in routes and "GET /bins/south" in routes
    assert routes["GET /bins/south"]["handler_nodes"] == ["function:src/lanes.js#showLane"]


DYNAMIC = r"""
const express = require('express');
const router = express.Router();

function listTitles(req, res) { res.json([]); }
function addTitle(req, res) { res.status(201).json({}); }

const catalogRoutes = [
  { method: 'get', path: '/titles', handler: listTitles },
  { method: 'post', path: '/titles', handler: addTitle },
];
for (const r of catalogRoutes) {
  router[r.method](r.path, r.handler);
}

function registerRemote(table) {
  for (const r of table) {
    router[r.method](r.path, r.handler);
  }
}

module.exports = { router, registerRemote };
"""


def test_dynamic_loop_stays_blind_spot_unrolled_loop_is_not_counted(tmp_path):
    _, db = _index(tmp_path, {"src/mixed.js": DYNAMIC})
    routes = _routes(db)
    assert "GET /titles" in routes and "POST /titles" in routes
    cov = _cov(db)
    spots = [b for b in cov.get("blind_spots") or [] if b["kind"] == "express_loop_routes"]
    assert len(spots) == 1 and spots[0]["count"] == 1
    assert spots[0]["samples"] == ["src/mixed.js:17"]
    assert spots[0]["reasons"] == {"src/mixed.js:17": "iterable not literal"}
    assert "iterable not literal" in spots[0]["what"]
    assert "src/mixed.js:13" not in spots[0]["samples"]


def test_loop_over_more_than_64_combinations_is_a_blind_spot(tmp_path):
    items = ", ".join(f"'g{i}'" for i in range(9))
    src = f"""
const express = require('express');
const app = express();
function showPair(req, res) {{ res.json({{}}); }}
for (const a of [{items}]) {{
  for (const b of [{items}]) {{
    app.get('/pair/' + a + '/' + b, showPair);
  }}
}}
module.exports = app;
"""
    _, db = _index(tmp_path, {"src/pairs.js": src})
    routes = _routes(db)
    assert not any(k.startswith("GET /pair/") for k in routes)
    cov = _cov(db)
    spots = [b for b in cov.get("blind_spots") or [] if b["kind"] == "express_loop_routes"]
    assert spots and "more than 64 combinations" in spots[0]["what"]
