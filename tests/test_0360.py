"""0.36.0: settings / feature flags read through project accessors by string key (#settings), and frontend calls made
through project HTTP wrappers linked to routes in the same graph."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.extractors import status as extractor_status
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
needs_php = pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
needs_ts = pytest.mark.skipif(not (shutil.which("node") and extractor_status("typescript")["installed"]),
                              reason="node + the TypeScript extractor are needed")


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT), "CG_CACHE": str(Path(cwd).parent / "cache")}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True,
                          text=True, env=e)


def _write(base: Path, files: dict):
    for rel, body in files.items():
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_text(body)


def _edges(db, kinds):
    import sqlite3
    c = sqlite3.connect(db)
    q = ",".join("?" * len(kinds))
    return {(s, d, k) for s, d, k in c.execute(f"SELECT src, dst, kind FROM edges WHERE kind IN ({q})", kinds)}


PHP = {
    "composer.json": '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}',
    "artisan": "",
    "app/Services/StockService.php": """<?php
namespace App\\Services;

class StockService
{
    public function requiresLotOnSale($store): bool
    {
        return $this->shopFlag($store, 'lots_required_on_sale');
    }

    private function shopFlag($store, string $key): bool
    {
        $flags = is_array($store->options) ? $store->options : [];
        return (bool) ($flags[$key] ?? false);
    }
}
""",
    "app/Http/Requests/UpdateStoreSettingsRequest.php": """<?php
namespace App\\Http\\Requests;

class UpdateStoreSettingsRequest
{
    public function rules(): array
    {
        return ['options.gift_wrap' => 'boolean', 'options.lots_required_on_sale' => 'boolean'];
    }
}
""",
}


@needs_php
def test_php_setting_accessors_readers_writers(tmp_path):
    r = tmp_path / "api"
    _write(r, PHP)
    (r / "out").mkdir()
    index_project(r, r / "out/g.db", "api")
    e = _edges(r / "out/g.db", ("READS_SETTING", "WRITES_SETTING"))
    assert ("method:App\\Services\\StockService::requiresLotOnSale", "setting:lots_required_on_sale", "READS_SETTING") in e, e
    assert any(d == "setting:gift_wrap" and k == "WRITES_SETTING" for _, d, k in e), e
    p = _cg(r, "readers", "setting:lots_required_on_sale", "--db", "out/g.db")
    assert "requiresLotOnSale" in p.stdout and "READS_SETTING" in p.stdout, p.stdout + p.stderr
    p = _cg(r, "readers", "setting:gift_wrap", "--db", "out/g.db")
    assert "written, never read in indexed code" in p.stdout, p.stdout
    p = _cg(r, "writers", "setting:lots_required_on_sale", "--db", "out/g.db")
    assert "WRITES_SETTING" in p.stdout, p.stdout
    assert "setting:lots_required_on_sale" in _cg(r, "search", "lots_required_on_sale", "--db", "out/g.db").stdout


@needs_php
def test_php_configured_accessor_and_namespace(tmp_path):
    r = tmp_path / "api"
    files = dict(PHP)
    files["app/Services/StockService.php"] = files["app/Services/StockService.php"].replace(
        "$flags[$key] ?? false", "false")   # not detectable automatically
    files[".cg.yaml"] = "settings:\n  accessors:\n    - {name: shopFlag, key_arg: 1, kind: read, namespace: shop}\n"
    _write(r, files)
    (r / "out").mkdir()
    index_project(r, r / "out/g.db", "api")
    e = _edges(r / "out/g.db", ("READS_SETTING",))
    assert ("method:App\\Services\\StockService::requiresLotOnSale", "setting:shop.lots_required_on_sale", "READS_SETTING") in e, e


@needs_ts
def test_ts_setting_accessors(tmp_path):
    r = tmp_path / "web"
    _write(r, {"package.json": '{"name": "w"}', "tsconfig.json": "{}", "src/flags.ts": """const flags: Record<string, boolean> = {}
export function shopFlag(shop: string, key: string): boolean { return flags[key] ?? false }
export function setFlag(key: string, v: boolean) { flags[key] = v }
export function check(shop: string) { return shopFlag(shop, 'lots_required') }
export function save() { setFlag('gift_wrap', true) }
"""})
    (r / "out").mkdir()
    index_project(r, r / "out/g.db", "web")
    e = _edges(r / "out/g.db", ("READS_SETTING", "WRITES_SETTING"))
    assert ("function:src/flags.ts#check", "setting:lots_required", "READS_SETTING") in e, e
    assert ("function:src/flags.ts#save", "setting:gift_wrap", "WRITES_SETTING") in e, e


@needs_php
def test_diff_impact_lists_changed_settings(tmp_path):
    r = tmp_path / "api"
    _write(r, PHP)
    g = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    (r / ".gitignore").write_text("out/\n")
    subprocess.run(g + ["add", "."], check=True)
    subprocess.run(g + ["commit", "-qm", "A"], check=True)
    (r / "out").mkdir()
    index_project(r, r / "out/g.db", "api")
    p = r / "app/Services/StockService.php"
    p.write_text(p.read_text().replace("'lots_required_on_sale'", "'lots_required_v2'"))
    res = json.loads(_cg(r, "diff-impact", "HEAD", "--db", "out/g.db", "--overlay", "--json").stdout)
    names = {s["name"] for s in res.get("settings") or []}
    assert "lots_required_v2" in names, res.get("settings")
    assert "Changed settings" in _cg(r, "diff-impact", "HEAD", "--db", "out/g.db", "--overlay").stdout


WRAP = {
    "composer.json": '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}',
    "artisan": "",
    "package.json": '{"dependencies":{"vue":"^3","axios":"^1"}}',
    "tsconfig.json": "{}",
    "routes/api.php": """<?php
use App\\Http\\Controllers\\PlaylistController;
use Illuminate\\Support\\Facades\\Route;
Route::get('/playlists', [PlaylistController::class, 'index']);
Route::post('/playlists', [PlaylistController::class, 'store']);
""",
    "app/Http/Controllers/PlaylistController.php": "<?php\nnamespace App\\Http\\Controllers;\nclass PlaylistController { public function index() { return []; } public function store() { return []; } }\n",
    "resources/js/services/http.ts": """import axios from 'axios'
const client = axios.create({ baseURL: '/api' })
class Http {
  async request(method: string, url: string, data?: unknown) { return client.request({ method, url, data }) }
  get(url: string) { return this.request('GET', url) }
  post(url: string, data?: unknown) { return this.request('POST', url, data) }
}
export const http = new Http()
""",
    "resources/js/stores/playlistStore.ts": """import { http } from '../services/http'
export function loadPlaylists() { return http.get('playlists') }
export function storePlaylist(d: unknown) { return http.post('playlists', d) }
""",
    "resources/js/stores/unrelated.ts": """const cache = { get(k: string) { return k } }
export function readName() { return cache.get('playlists') }
""",
}


@needs_php
@needs_ts
def test_http_wrapper_calls_link_to_routes_in_one_graph(tmp_path):
    r = tmp_path / "mono"
    _write(r, WRAP)
    (r / "out").mkdir()
    index_project(r, r / "out/g.db", "mono")
    e = _edges(r / "out/g.db", ("HTTP_CALLS", "MATCHES_ROUTE"))
    assert ("function:resources/js/stores/playlistStore.ts#loadPlaylists", "http:GET /api/playlists", "HTTP_CALLS") in e, e
    assert ("function:resources/js/stores/playlistStore.ts#storePlaylist", "http:POST /api/playlists", "HTTP_CALLS") in e, e
    assert ("http:GET /api/playlists", "route:GET /api/playlists", "MATCHES_ROUTE") in e, e
    assert ("http:POST /api/playlists", "route:POST /api/playlists", "MATCHES_ROUTE") in e, e
    assert not any(s.endswith("#readName") and "/playlists" in d for s, d, k in e if k == "HTTP_CALLS"), e


@needs_php
@needs_ts
def test_http_wrapper_config_override(tmp_path):
    r = tmp_path / "mono"
    files = dict(WRAP)
    files["resources/js/services/http.ts"] = "export const api = { fetchList(u: string) { return Promise.resolve(u) } }\n"
    files["resources/js/stores/playlistStore.ts"] = """import { api } from '../services/http'
export function loadPlaylists() { return api.fetchList('/playlists') }
"""
    files[".cg.yaml"] = "http_wrappers:\n  wrappers:\n    - {name: fetchList, url_arg: 0, method: GET, base_prefix: api}\n"
    _write(r, files)
    (r / "out").mkdir()
    index_project(r, r / "out/g.db", "mono")
    e = _edges(r / "out/g.db", ("HTTP_CALLS", "MATCHES_ROUTE"))
    assert ("http:GET /api/playlists", "route:GET /api/playlists", "MATCHES_ROUTE") in e, e
