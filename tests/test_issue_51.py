"""Issue #51: preset entry-point conventions, Rust web guard presets, cross-app starters at link time,
and monorepo apps extras (combined graph of more than two apps, root `.cg.yaml` merged into every app)."""
import json
import sqlite3
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.apps import index_apps  # noqa: E402
from cg_code_graph.config import effective, load, merge_workspace_config, parse  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402
from cg_code_graph.routes import routes_report  # noqa: E402
from cg_code_graph.starters import for_graph  # noqa: E402
from native_util import TS_SKIP, have_tree_sitter, index as rust_index  # noqa: E402
from sample import needs_php  # noqa: E402


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body).lstrip("\n"))
    return root


def q(db, sql, params=()):
    c = sqlite3.connect(db)
    try:
        return c.execute(sql, params).fetchall()
    finally:
        c.close()


# ------------------------------------------------------------------ 1. entry-point conventions

DJANGO_CMD = {
    "manage.py": "#!/usr/bin/env python\n",
    "requirements.txt": "django\n",
    "shop/__init__.py": "",
    "shop/management/__init__.py": "",
    "shop/management/commands/__init__.py": "",
    "shop/management/commands/sync_stock.py": '''
        from django.core.management.base import BaseCommand

        class Command(BaseCommand):
            help = "sync"

            def handle(self, *args, **kwargs):
                return 1
        ''',
}

LARAVEL_CMD = {
    "artisan": "#!/usr/bin/env php\n",
    "composer.json": '{"require": {"laravel/framework": "^11.0"}}',
    "app/Console/Commands/SyncWarehouseCommand.php": '''
        <?php
        namespace App\\Console\\Commands;
        use Illuminate\\Console\\Command;
        class SyncWarehouseCommand extends Command {
            protected $signature = "warehouse:sync";
            public function handle() { return 0; }
        }
        ''',
    "routes/console.php": '''
        <?php
        use Illuminate\\Support\\Facades\\Artisan;
        Artisan::command("mail:send", function () {
            return 0;
        });
        ''',
}


def test_django_management_command_from_preset(tmp_path):
    db = tmp_path / "dj.db"
    index_project(write(tmp_path / "dj", DJANGO_CMD), db, "dj")
    kinds = dict(q(db, "SELECT id, entry_kind FROM nodes WHERE kind='command'"))
    assert kinds.get("command:sync_stock") == "management_command"
    attrs = json.loads(q(db, "SELECT attrs FROM nodes WHERE id='command:sync_stock'")[0][0])
    assert attrs.get("convention") == "management_command"
    assert "preset django" in (attrs.get("source") or "")
    # the convention lives in the preset, not as a hardcoded path in the plugin
    src = (ROOT / "cg_code_graph/plugins/django/extras.py").read_text()
    assert 'parts[-2] == "commands"' not in src
    preset = (ROOT / "cg_code_graph/presets/django.yaml").read_text()
    assert "management/commands" in preset and "handle" in preset


@needs_php
def test_laravel_console_command_from_preset(tmp_path):
    db = tmp_path / "lv.db"
    index_project(write(tmp_path / "lv", LARAVEL_CMD), db, "lv")
    kinds = dict(q(db, "SELECT id, entry_kind FROM nodes WHERE kind='command'"))
    assert kinds.get("command:warehouse:sync") == "artisan_command"
    # Artisan::command closure
    assert kinds.get("command:mail:send") == "artisan_command"
    attrs = json.loads(q(db, "SELECT attrs FROM nodes WHERE id='command:warehouse:sync'")[0][0])
    assert attrs.get("convention") in ("artisan_class", "artisan_command_class")
    preset = (ROOT / "cg_code_graph/presets/laravel.yaml").read_text()
    assert "Artisan::command" in preset and "Console/Commands" in preset


def test_custom_cg_yaml_entry_point_and_config_show(tmp_path):
    root = write(tmp_path / "custom", {
        "jobs/nightly.py": '''
            class Nightly:
                def run(self):
                    return 1
            ''',
        ".cg.yaml": '''
            version: 1
            entry_points:
              - {files: "jobs/*.py", class: Nightly, method: run, entry_kind: scheduled}
            ''',
    })
    db = tmp_path / "custom.db"
    index_project(root, db, "custom")
    rows = q(db, "SELECT id, entry_kind, attrs FROM nodes WHERE kind='method' AND name='run'")
    assert rows, "Nightly.run was not indexed"
    assert rows[0][1] == "scheduled"
    attrs = json.loads(rows[0][2] or "{}")
    assert "entry_points" in (attrs.get("entry_from") or "")
    parsed = parse({"entry_points": [{"files": "jobs/*.py", "class": "Nightly", "method": "run"}]})
    assert parsed["entry_points"][0]["method"] == "run"
    shown = effective(root)
    labels = [r for r in shown["rows"] if r["key"] == "entry_points"]
    assert labels and any("Nightly" in str(r["value"]) or "jobs/*.py" in str(r["value"]) for r in labels)
    assert any(".cg.yaml" in r["source"] for r in labels)


def test_config_show_lists_preset_entry_points(tmp_path):
    root = write(tmp_path / "dj", DJANGO_CMD)
    rows = [r for r in effective(root)["rows"] if r["key"] == "entry_points"]
    assert any("management_command" in str(r["value"]) and r["source"] == "preset django" for r in rows)


# ------------------------------------------------------------------ 2. Rust web guard presets

@pytest.mark.skipif(not have_tree_sitter(), reason=TS_SKIP)
def test_axum_and_actix_guarded_routes(tmp_path):
    db, res = rust_index(ROOT / "tests" / "rust_routes_fixture", CG_RUST_SCIP="0")
    st = GraphStore(db)
    applied = ((st.meta().get("stats") or {}).get("presets") or {}).get("applied") or []
    assert "axum" in applied and "actix-web" in applied
    report = routes_report(st)
    by_name = {i["name"]: i for i in report["items"]}
    me = next((i for i in report["items"] if "/me" in i["name"]), None)
    assert me, [i["name"] for i in report["items"]]
    guards = " ".join(g["name"] for g in me["guards"]).lower()
    assert "require_auth" in guards or "authuser" in guards or "claims" in guards
    secret = next((i for i in report["items"] if "actix/secret" in i["name"]), None)
    assert secret, [i["name"] for i in report["items"]]
    sg = " ".join(g["name"] for g in secret["guards"]).lower()
    assert "auth" in sg or "authuser" in sg
    ping = next((i for i in report["items"] if "legacy/ping" in i["name"]), None)
    assert ping, [i["name"] for i in report["items"]]
    # attribute route in another file is not given main.rs wrap/guard names
    pg = " ".join(g["name"] for g in ping["guards"]).lower()
    assert "auth_guard" not in pg
    st.db.close()


# ------------------------------------------------------------------ 3. starters at link time

def test_linked_graph_records_cross_app_starters(tmp_path):
    api = write(tmp_path / "api", {
        "manage.py": "#!/usr/bin/env python\n",
        "requirements.txt": "django\n",
        "shop/__init__.py": "",
        "shop/models.py": '''
            from django.db import models

            class Item(models.Model):
                name = models.CharField(max_length=40)

                class Meta:
                    db_table = "shop_item"
            ''',
        "shop/views.py": '''
            from django.http import JsonResponse
            from .models import Item

            def items(request):
                Item.objects.create(name="x")
                return JsonResponse({"ok": True})
            ''',
        "shop/urls.py": '''
            from django.urls import path
            from . import views
            urlpatterns = [path("api/items", views.items)]
            ''',
        "mysite/__init__.py": "",
        "mysite/urls.py": '''
            from django.urls import include, path
            urlpatterns = [path("", include("shop.urls"))]
            ''',
    })
    web = write(tmp_path / "web", {
        "package.json": '{"name": "web"}',
        "tsconfig.json": '{"compilerOptions": {"target": "es2020", "module": "esnext"}, "include": ["src"]}',
        "src/shop.ts": '''
            export function load() { return fetch("/api/items") }
            export function missing() { return fetch("/api/missing") }
            ''',
    })
    be, fe, out = tmp_path / "api.db", tmp_path / "web.db", tmp_path / "linked.db"
    api_stats = index_project(api, be, "api")
    web_stats = index_project(web, fe, "web")
    assert api_stats.get("starters"), "backend graph should record starters to preserve"
    link(str(be), str(fe), str(out), "api", "web")
    st = GraphStore(out)
    recorded = (st.meta().get("stats") or {}).get("starters")
    assert isinstance(recorded, list) and recorded
    assert recorded == for_graph(st)
    ids = {s["id"] for s in recorded}
    assert any(i.startswith("api:") for i in ids)  # preserved input starters
    assert any(s.get("cross_app") for s in recorded)
    assert "starter_unmatched_endpoints" in ids
    st.db.close()
    assert isinstance(web_stats.get("starters"), list)


# ------------------------------------------------------------------ 4. monorepo apps extras

def test_frontend_linked_to_two_backends_is_one_graph(tmp_path):
    root = write(tmp_path / "mono", {
        ".cg.yaml": '''
            version: 1
            apps:
              - {name: orders, root: apps/orders, role: backend}
              - {name: billing, root: apps/billing, role: backend}
              - {name: web, root: apps/web, role: frontend}
            ''',
        "apps/orders/requirements.txt": "fastapi\n",
        "apps/orders/app.py": '''
            from fastapi import FastAPI
            app = FastAPI()
            @app.get("/api/orders")
            def list_orders():
                return []
            ''',
        "apps/billing/requirements.txt": "fastapi\n",
        "apps/billing/app.py": '''
            from fastapi import FastAPI
            app = FastAPI()
            @app.get("/api/invoices")
            def list_invoices():
                return []
            ''',
        "apps/web/package.json": '{"name": "web"}',
        "apps/web/tsconfig.json": '{"compilerOptions": {"target": "es2020", "module": "esnext"}, "include": ["src"]}',
        "apps/web/src/api.ts": '''
            export const orders = () => fetch("/api/orders")
            export const invoices = () => fetch("/api/invoices")
            export const missing = () => fetch("/api/missing")
            ''',
    })
    db = tmp_path / "out" / "mono.db"
    summary = index_apps(root, db, load(root))
    assert summary["db_is"].startswith("combined graph")
    assert {a["name"] for a in summary["apps"]} == {"orders", "billing", "web"}
    meta = GraphStore(db).meta()
    assert set(meta["repos"]) == {"orders", "billing", "web"}
    pairs = {(x["frontend"], x["backend"]) for x in summary["links"]}
    assert ("web", "orders") in pairs and ("web", "billing") in pairs
    matched = {(x["frontend"], x["backend"]): x["endpoints_matched"] for x in summary["links"]}
    assert matched[("web", "orders")] == 1 and matched[("web", "billing")] == 1
    assert not (db.parent / "mono.web+orders.db").exists()
    recorded = (meta.get("stats") or {}).get("starters")
    assert isinstance(recorded, list) and recorded
    assert any(s.get("cross_app") for s in recorded)
    assert "starter_unmatched_endpoints" in {s["id"] for s in recorded}


def test_root_cg_yaml_merged_into_every_app(tmp_path):
    root = write(tmp_path / "mono", {
        ".cg.yaml": '''
            version: 1
            exclude: ["legacy/**"]
            auth:
              extra_patterns: ["requireTenantMember"]
            entry_points:
              - {files: "jobs/*.py", class: Nightly, method: run, entry_kind: scheduled}
            apps:
              - {name: api, root: apps/api, role: backend}
              - {name: web, root: apps/web, role: frontend, links: [api]}
            ''',
        "apps/api/.cg.yaml": "version: 1\nexclude: [\"tmp/**\"]\n",
        "apps/api/requirements.txt": "fastapi\n",
        "apps/api/app.py": "def ping():\n    return 1\n",
        "apps/api/legacy/old.py": "def old():\n    return 0\n",
        "apps/api/jobs/nightly.py": '''
            class Nightly:
                def run(self):
                    return 1
            ''',
        "apps/web/app.py": "def ui():\n    return 1\n",
    })
    merged = merge_workspace_config(load(root), load(root / "apps/api"), "apps/api")
    assert "legacy/**" in merged["exclude"] and "tmp/**" in merged["exclude"]
    assert "requireTenantMember" in merged["auth"]["extra_patterns"]
    assert merged["entry_points"]
    db = tmp_path / "out" / "mono.db"
    index_apps(root, db, load(root))
    api_db = tmp_path / "out" / "mono.api.db"
    files = {r[0] for r in q(api_db, "SELECT DISTINCT file FROM nodes WHERE file IS NOT NULL")}
    assert "legacy/old.py" not in files
    assert "app.py" in files
    kinds = q(api_db, "SELECT entry_kind FROM nodes WHERE kind='method' AND name='run'")
    assert kinds and kinds[0][0] == "scheduled"
    cfg = (GraphStore(api_db).meta().get("stats") or {}).get("config") or {}
    assert "requireTenantMember" in ((cfg.get("auth") or {}).get("extra_patterns") or [])
