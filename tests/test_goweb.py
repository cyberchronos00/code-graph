"""Go web frameworks (#166 part 2): net/http, Gin, Echo, Chi, GORM, sqlc, Wire/fx, cobra/cron, httptest."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
pytest.importorskip("tree_sitter_go")
from cg_code_graph.core.detect import detect  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph import query as Q  # noqa: E402
from cg_code_graph.routes import routes_report  # noqa: E402

SHOP = ROOT / "examples" / "bookstore-go"


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _index(tmp_path, root, name="goweb"):
    db = tmp_path / f"{name}.db"
    old = os.environ.get("CG_GO_SCIP")
    os.environ["CG_GO_SCIP"] = "0"
    try:
        st = index_project(root, db, name)
    finally:
        if old is None:
            os.environ.pop("CG_GO_SCIP", None)
        else:
            os.environ["CG_GO_SCIP"] = old
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return st, con, db


def _ids(con, kind=None):
    if kind:
        return {r[0] for r in con.execute("select id from nodes where kind=?", (kind,))}
    return {r[0] for r in con.execute("select id from nodes")}


def _attrs(con, nid):
    row = con.execute("select attrs from nodes where id=?", (nid,)).fetchone()
    assert row is not None, nid
    return json.loads(row["attrs"] or "{}")


def _edges(con, kind):
    return {(r[0], r[1]) for r in con.execute("select src, dst from edges where kind=?", (kind,))}


def test_bookstore_go_routes_impact_tests_coverage(tmp_path):
    st, con, db = _index(tmp_path, SHOP, "bookstore-go")
    assert st["coverage"]["setup"]["frameworks"] == ["chi"]
    assert st["coverage"]["setup"]["presets"] == ["common", "go", "goweb"]
    assert detect(SHOP)["frameworks"] == {"chi": {}}
    routes = {r["id"] for r in con.execute("select id from nodes where kind='route'")}
    assert routes == {
        "route:GET /api/books", "route:GET /api/books/{id}", "route:GET /api/books/{id}/availability",
        "route:POST /api/books", "route:POST /api/orders", "route:GET /api/orders/{id}",
        "route:GET /healthz",
    }
    assert _attrs(con, "route:POST /api/books")["middleware"] == ["requireAdmin"]
    assert _attrs(con, "route:POST /api/orders")["middleware"] == ["authMiddleware"]
    assert _attrs(con, "route:GET /api/orders/{id}")["middleware"] == ["authMiddleware"]
    assert "middleware" not in _attrs(con, "route:GET /api/books")
    report = routes_report(GraphStore(db))
    unauth = {i["name"] for i in report["items"] if not i["has_auth"]}
    assert "GET /api/books" in unauth and "GET /healthz" in unauth
    assert "POST /api/books" not in unauth
    imp = Q.impact(GraphStore(db), "table:store_books")
    callers = {c["id"] for c in imp["callers"]}
    assert "method:example.com/bookstore/internal/handlers.Handler.ListBooks" in callers
    assert "method:example.com/bookstore/internal/handlers.Handler.GetBook" in callers
    assert "method:example.com/bookstore/internal/handlers.Handler.CreateBook" in callers
    assert "method:example.com/bookstore/internal/orders.Handler.Place" in callers
    assert "method:example.com/bookstore/internal/store.Queries.ReserveStock" in callers
    entries = {(e["entry_kind"], e["name"]) for e in imp["entry_points"]}
    assert ("http_route", "GET /api/books") in entries
    assert ("http_route", "POST /api/orders") in entries
    assert ("cli_command", "sync") in entries
    tests = Q.tests_covering(GraphStore(db), "function:example.com/bookstore/internal/pricing.LineTotal")
    assert [t["name"] for t in tests["direct"]] == ["TestLineTotal"]
    assert tests["direct"][0]["framework"] == "go test"
    trans = {t["name"]: t for t in tests["transitive"]}
    assert "TestPlaceOrder" in trans
    kinds = [p["kind"] for p in trans["TestPlaceOrder"]["path"]]
    assert "TEST_HTTP" in kinds
    cov = st["coverage"]["languages"][0]
    assert cov["language"] == "go" and cov["files"] == 10 and cov["status"] == "heuristic"


def test_gin_echo_and_nhttp_strip_prefix(tmp_path):
    gin = _write(tmp_path / "gin", {
        "go.mod": "module example.com/ginshop\n\ngo 1.22\n\nrequire github.com/gin-gonic/gin v1.9.1\n",
        "main.go": '''package main
import "github.com/gin-gonic/gin"
func list(c *gin.Context) {}
func auth(c *gin.Context) {}
func main() {
	r := gin.Default()
	api := r.Group("/api", auth)
	api.GET("/books/:id", list)
	r.POST("/books", list)
}
''',
    })
    st, con, _ = _index(tmp_path, gin, "gin")
    assert "gin" in st["coverage"]["setup"]["frameworks"]
    assert "goweb" in st["coverage"]["setup"]["presets"]
    assert "route:GET /api/books/{id}" in _ids(con, "route")
    assert _attrs(con, "route:GET /api/books/{id}")["middleware"] == ["auth"]
    assert "route:POST /books" in _ids(con, "route")

    echo = _write(tmp_path / "echo", {
        "go.mod": "module example.com/echoshop\n\ngo 1.22\n\nrequire github.com/labstack/echo/v4 v4.11.0\n",
        "main.go": '''package main
import "github.com/labstack/echo/v4"
func get(c echo.Context) error { return nil }
func jwt(next echo.HandlerFunc) echo.HandlerFunc { return next }
func main() {
	e := echo.New()
	g := e.Group("/v1", jwt)
	g.GET("/items/:id", get)
}
''',
    })
    st, con, _ = _index(tmp_path, echo, "echo")
    assert "echo" in st["coverage"]["setup"]["frameworks"]
    assert "route:GET /v1/items/{id}" in _ids(con, "route")
    assert "jwt" in (_attrs(con, "route:GET /v1/items/{id}").get("middleware") or [])

    nhttp = _write(tmp_path / "nhttp", {
        "go.mod": "module example.com/nhttp\n\ngo 1.22\n",
        "main.go": '''package main
import "net/http"
func book(w http.ResponseWriter, r *http.Request) {}
func health(w http.ResponseWriter, r *http.Request) {}
func main() {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /books/{id}", book)
	mux.HandleFunc("GET /files/{rest...}", book)
	api := http.NewServeMux()
	api.HandleFunc("GET /healthz", health)
	http.Handle("/api/", http.StripPrefix("/api", api))
}
''',
    })
    st, con, _ = _index(tmp_path, nhttp, "nhttp")
    assert st["coverage"]["setup"]["frameworks"] == ["net/http"]
    ids = _ids(con, "route")
    assert "route:GET /books/{id}" in ids
    assert "route:GET /files/{rest*}" in ids
    assert "route:GET /api/healthz" in ids


def test_chi_route_group_with_mount(tmp_path):
    root = _write(tmp_path / "chi", {
        "go.mod": "module example.com/chishop\n\ngo 1.22\n\nrequire github.com/go-chi/chi/v5 v5.1.0\n",
        "main.go": '''package main
import (
	"net/http"
	"github.com/go-chi/chi/v5"
)
func list(w http.ResponseWriter, r *http.Request) {}
func auth(next http.Handler) http.Handler { return next }
func main() {
	r := chi.NewRouter()
	r.Route("/api", func(r chi.Router) {
		r.Get("/books/{id}", list)
		r.With(auth).Post("/books", list)
	})
	r.Group(func(r chi.Router) {
		r.Use(auth)
		r.Get("/me", list)
	})
	sub := chi.NewRouter()
	sub.Get("/ping", list)
	r.Mount("/internal", sub)
}
''',
    })
    _, con, _ = _index(tmp_path, root, "chi")
    ids = _ids(con, "route")
    assert "route:GET /api/books/{id}" in ids
    assert "route:POST /api/books" in ids
    assert _attrs(con, "route:POST /api/books")["middleware"] == ["auth"]
    assert "route:GET /me" in ids
    assert _attrs(con, "route:GET /me")["middleware"] == ["auth"]
    assert "route:GET /internal/ping" in ids


def test_wire_fx_bound_to(tmp_path):
    root = _write(tmp_path / "di", {
        "go.mod": '''module example.com/di
go 1.22
require (
	github.com/google/wire v0.6.0
	go.uber.org/fx v1.22.0
)
''',
        "pricing.go": '''package di
type Pricer interface { Line(n int) int }
type Default struct{}
func (Default) Line(n int) int { return n }
func NewDefault() Default { return Default{} }
type Handler struct{ P Pricer }
func NewHandler(p Pricer) Handler { return Handler{P: p} }
''',
        "wire.go": '''//go:build wireinject
package di
import "github.com/google/wire"
func Init() Handler {
	wire.Build(NewDefault, NewHandler)
	return Handler{}
}
''',
        "fx.go": '''package di
import "go.uber.org/fx"
func Run() {
	fx.New(fx.Provide(NewDefault, NewHandler))
}
''',
    })
    _, con, _ = _index(tmp_path, root, "di")
    bound = _edges(con, "BOUND_TO")
    assert ("class:example.com/di.Pricer", "class:example.com/di.Default") in bound


def test_gorm_and_sqlc_tables(tmp_path):
    root = _write(tmp_path / "data", {
        "go.mod": "module example.com/data\n\ngo 1.22\n\nrequire gorm.io/gorm v1.25.0\n",
        "sqlc.yaml": '''version: "2"
sql:
  - engine: postgresql
    queries: db/query.sql
    schema: db/schema.sql
    gen:
      go:
        package: store
        out: store
''',
        "db/schema.sql": "CREATE TABLE store_books (id INTEGER PRIMARY KEY);\n",
        "db/query.sql": '''-- name: GetBook :one
SELECT id, title FROM store_books WHERE id = ?;

-- name: ReserveStock :exec
UPDATE store_books SET stock = stock - 1 WHERE id = ?;
''',
        "store/models.go": '''package store
import "gorm.io/gorm"
type Book struct { ID int; Title string }
func (Book) TableName() string { return "store_books" }
type Order struct { ID int }
func Load(db *gorm.DB) {
	var b Book
	db.First(&b, 1)
	db.Create(&b)
	db.Model(&Book{}).Updates(Book{Title: "x"})
	db.Table("store_books").Find(&b)
	var o Order
	db.Save(&o)
}
''',
    })
    _, con, _ = _index(tmp_path, root, "data")
    reads = _edges(con, "READS_TABLE")
    writes = _edges(con, "WRITES_TABLE")
    assert ("method:example.com/data/store.Queries.GetBook", "table:store_books") in reads
    assert ("method:example.com/data/store.Queries.ReserveStock", "table:store_books") in writes
    load = "function:example.com/data/store.Load"
    assert (load, "table:store_books") in reads
    assert (load, "table:store_books") in writes
    assert (load, "table:orders") in writes  # Order -> orders


def test_cobra_cron_http_clients_and_httptest(tmp_path):
    root = _write(tmp_path / "cli", {
        "go.mod": '''module example.com/cli
go 1.22
require (
	github.com/go-chi/chi/v5 v5.1.0
	github.com/spf13/cobra v1.8.1
	github.com/robfig/cron/v3 v3.0.1
	github.com/go-resty/resty/v2 v2.13.1
)
''',
        "main.go": '''package main
import (
	"net/http"
	"github.com/go-chi/chi/v5"
	"github.com/spf13/cobra"
	"github.com/robfig/cron/v3"
	"github.com/go-resty/resty/v2"
)
func ping(w http.ResponseWriter, r *http.Request) {}
func job() {}
func run(cmd *cobra.Command, args []string) error {
	http.Get("http://example.com/api/books/1")
	http.Post("http://example.com/api/orders", "application/json", nil)
	http.NewRequest("GET", "/api/books/{id}", nil)
	c := resty.New()
	c.R().Get("/api/books/2")
	return nil
}
func main() {
	r := chi.NewRouter()
	r.Get("/api/books/{id}", ping)
	r.Post("/api/orders", ping)
	cmd := &cobra.Command{Use: "sync", RunE: run}
	_ = cmd.Execute()
	cr := cron.New()
	cr.AddFunc("@every 1h", job)
	_ = r
}
''',
        "main_test.go": '''package main
import (
	"net/http"
	"net/http/httptest"
	"testing"
	"github.com/go-chi/chi/v5"
)
func TestPing(t *testing.T) {
	r := chi.NewRouter()
	r.Get("/api/books/{id}", ping)
	req := httptest.NewRequest("GET", "/api/books/1", nil)
	rr := httptest.NewRecorder()
	r.ServeHTTP(rr, req)
	srv := httptest.NewServer(r)
	http.Get(srv.URL + "/api/books/1")
	t.Run("again", func(t *testing.T) {
		httptest.NewRequest("POST", "/api/orders", nil)
	})
}
type Suite struct{}
func (s *Suite) TestSuitePing() {}
''',
    })
    _, con, db = _index(tmp_path, root, "cli")
    assert "command:sync" in _ids(con)
    row = con.execute("select entry_kind from nodes where id='command:sync'").fetchone()
    assert row["entry_kind"] == "cli_command"
    assert ("command:sync", "function:example.com/cli.run") in _edges(con, "HANDLED_BY")
    assert any(dst == "function:example.com/cli.job" for _, dst in _edges(con, "SCHEDULES"))
    http = _ids(con, "http")
    assert any(i.startswith("http:GET ") and "/api/books" in i for i in http)
    assert any("POST" in i and "/api/orders" in i for i in http)
    tests = {r["id"]: json.loads(r["attrs"] or "{}")
             for r in con.execute("select id, attrs from nodes where entry_kind='test'")}
    assert any(n.endswith("TestPing") or n.endswith(".TestPing") or "TestPing" in n for n in tests)
    assert any(a.get("subtest") == "again" for a in tests.values())
    assert any("TestSuitePing" in n for n in tests)
    http_edges = list(con.execute("select src, dst, attrs from edges where kind='TEST_HTTP'"))
    dests = {r["dst"] for r in http_edges}
    assert "route:GET /api/books/{id}" in dests
    covering = Q.tests_covering(GraphStore(db), "route:GET /api/books/{id}")
    names = {t["name"] for t in covering["direct"] + covering["transitive"]}
    assert "TestPing" in names
