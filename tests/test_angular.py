"""Angular: router pages, templates, HttpClient, DI, interceptors and Jasmine tests."""
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sample import EXTRACTOR_DEPS  # noqa: E402

pytestmark = pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")

EX = ROOT / "examples"
_S: dict = {}


def build() -> dict:
    if _S:
        return _S
    from cg_code_graph.indexer import index_project
    from cg_code_graph.link import link
    d = Path(tempfile.mkdtemp(prefix="codegraph-ng-"))
    _S["stats"] = index_project(EX / "bookstore-angular", d / "ng.db", "bookstore-angular")
    _S["ng"] = d / "ng.db"
    index_project(EX / "bookstore-django", d / "dj.db", "bookstore-django")
    _S["dj"] = d / "dj.db"
    _S["linked"] = d / "linked.db"
    link(str(d / "dj.db"), str(d / "ng.db"), str(d / "linked.db"),
         backend_name="bookstore-django", frontend_name="bookstore-angular")
    return _S


def db(name="ng"):
    return sqlite3.connect(build()[name])


def edge(src, kind, dst, name="ng"):
    r = db(name).execute(
        "SELECT confidence, attrs FROM edges WHERE src=? AND kind=? AND dst=?", (src, kind, dst)).fetchone()
    return (r[0], json.loads(r[1] or "{}")) if r else None


def ids(kind, name="ng"):
    return {r[0] for r in db(name).execute("SELECT id FROM nodes WHERE kind=?", (kind,))}


def cg(*args):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True)


def test_router_link_array_with_call_expression():
    from cg_code_graph.plugins.ts.angular_template import scan_template
    scanned = scan_template(
        """<a [routerLink]="['/article', article().slug]">x</a>\n"""
        """<a [routerLink]="['/books', b.id]">y</a>\n""",
        "preview.html",
    )
    paths = [n["path"] for n in scanned["nav"]]
    assert paths == ["/article/{slug}", "/books/{id}"]


def test_detect_package_and_angular_json(tmp_path):
    from cg_code_graph.plugins.ts.angular import extractor_cfg, is_angular
    assert not is_angular(tmp_path)
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"@angular/core": "19.0.0"}}), encoding="utf-8")
    assert is_angular(tmp_path)
    assert extractor_cfg(tmp_path)["test_runner"] == "jasmine"
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "angular.json").write_text("{}", encoding="utf-8")
    assert is_angular(bare)


def test_coverage_pages_and_cli():
    st = build()["stats"]
    assert st["coverage"]["setup"]["frameworks"] == ["angular"]
    assert st["coverage"]["setup"]["presets"] == ["common", "typescript", "angular"]
    langs = {e["language"]: e for e in st["coverage"]["languages"]}
    assert langs["typescript"]["status"] == "exact"
    pages = ids("page")
    assert pages == {
        "page:angular:/",
        "page:angular:/books/:id",
        "page:angular:/admin",
        "page:angular:/admin/books",
    }
    routes = cg("routes", "--db", build()["ng"])
    assert routes.returncode == 0
    assert "4 app screens" in routes.stdout
    search = cg("search", "", "--kind", "page", "--db", build()["ng"])
    assert "page:angular:/" in search.stdout
    assert "page:angular:/books/:id" in search.stdout
    cov = cg("coverage", "--db", build()["ng"])
    assert "frameworks: angular" in cov.stdout
    assert "presets: common, typescript, angular" in cov.stdout


def test_page_guards_router_link_and_template():
    attrs = json.loads(db().execute("SELECT attrs FROM nodes WHERE id=?",
                                    ("page:angular:/books/:id",)).fetchone()[0])
    assert attrs["guards"] == ["authGuard"]
    assert attrs["framework"] == "angular"
    assert attrs["route"] == "/books/:id"
    assert edge("page:angular:/books/:id", "RENDERS",
                "class:src/app/book-detail/book-detail.component.ts#BookDetailComponent")
    assert edge("page:angular:/books/:id", "CALLS", "function:src/app/auth.guard.ts#authGuard")
    nav = edge("class:src/app/book-list/book-list.component.ts#BookListComponent",
               "NAVIGATES_TO", "page:angular:/books/:id")
    assert nav and nav[1]["via"] == "link"
    row = db().execute(
        "SELECT file, line FROM edges WHERE src=? AND kind='NAVIGATES_TO' AND dst=?",
        ("class:src/app/book-list/book-list.component.ts#BookListComponent",
         "page:angular:/books/:id")).fetchone()
    assert row[0] == "src/app/book-list/book-list.component.html"
    assert edge("class:src/app/book-list/book-list.component.ts#BookListComponent", "RENDERS",
                "class:src/app/book-card/book-card.component.ts#BookCardComponent")
    click = edge("class:src/app/book-detail/book-detail.component.ts#BookDetailComponent", "CALLS",
                 "method:src/app/book-detail/book-detail.component.ts#BookDetailComponent.order")
    assert click and click[0] == "exact"
    sel = json.loads(db().execute("SELECT attrs FROM nodes WHERE id=?",
                                  ("class:src/app/book-list/book-list.component.ts#BookListComponent",)).fetchone()[0])
    assert sel["selector"] == "app-book-list"
    node = cg("node", "page:angular:/books/:id", "--db", build()["ng"])
    assert "guards=" in node.stdout and "authGuard" in node.stdout
    assert "book-list.component.html" in node.stdout


def test_http_di_interceptors_and_jasmine():
    assert "http:GET /api/books" in ids("http")
    assert "http:GET /api/books/{id}" in ids("http")
    assert "http:POST /api/orders" in ids("http")
    http_attrs = json.loads(db().execute("SELECT attrs FROM nodes WHERE id=?",
                                         ("http:POST /api/orders",)).fetchone()[0])
    assert http_attrs["client"] == "angular-http"
    assert http_attrs["interceptors"] == ["authInterceptor"]
    call = edge("method:src/app/orders.service.ts#OrdersService.place", "HTTP_CALLS", "http:POST /api/orders")
    assert call and call[1]["interceptors"] == ["authInterceptor"]
    assert edge("class:src/app/books.service.ts#BooksService", "INJECTS",
                "class:src/app/pricing.ts#DefaultPricing")
    bound = edge("constant:src/app/pricing.ts#PRICING", "BOUND_TO",
                 "class:src/app/pricing.ts#DefaultPricing")
    assert bound and bound[1]["via"] == "angular-di"
    fw = json.loads(db().execute(
        "SELECT attrs FROM nodes WHERE id=?",
        ("test:src/app/books.service.spec.ts#BooksService > lists books",)).fetchone()[0])
    assert fw["framework"] == "jasmine"
    assert edge("test:src/app/book-list/book-list.component.spec.ts#BookListComponent > creates",
                "TEST_USES", "class:src/app/book-list/book-list.component.ts#BookListComponent")
    assert edge("test:src/app/books.service.spec.ts#BooksService > lists books",
                "TEST_HTTP", "http:GET /api/books")


def test_link_django_impact_order_table():
    assert edge("http:POST /api/orders", "MATCHES_ROUTE", "route:POST /api/orders/", name="linked")
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph.query import impact
    imp = impact(GraphStore(build()["linked"]), "table:catalog_order")
    entries = {(e["entry_kind"], e["id"]) for e in imp["entry_points"]}
    assert ("ui_page", "page:angular:/books/:id") in entries
    text = cg("impact", "table:catalog_order", "--db", build()["linked"])
    assert "page:angular:/books/:id" in text.stdout
    assert "OrdersService.place" in text.stdout
    link = cg("link", "--backend", build()["dj"], "--frontend", build()["ng"], "--db",
              Path(tempfile.mkdtemp()) / "cli-linked.db")
    assert link.returncode == 0
