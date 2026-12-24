"""ASP.NET Core: controllers, minimal APIs, MapGroup, guards, DI, EF Core, hosted services, clients, tests."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
pytest.importorskip("tree_sitter_c_sharp")
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph import query as Q  # noqa: E402
from cg_code_graph.link import link  # noqa: E402
from cg_code_graph.routes import routes_report  # noqa: E402

SHOP = ROOT / "examples" / "bookstore-aspnet"
AND = ROOT / "examples" / "bookstore-android"


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _index(tmp_path, root, name="aspnet"):
    db = tmp_path / f"{name}.db"
    st = index_project(root, db, name)
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return st, con, db


def _attrs(con, nid):
    row = con.execute("select attrs from nodes where id=?", (nid,)).fetchone()
    return json.loads(row["attrs"] or "{}")


def _edges(con, kind):
    return {(r[0], r[1]) for r in con.execute("select src, dst from edges where kind=?", (kind,))}


WEB = '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n'


def test_controllers_tokens_constraints_and_guards(tmp_path):
    root = _write(tmp_path / "ctrl", {
        "App.csproj": WEB,
        "Controllers/OrdersController.cs": """\
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;

[ApiController]
[Route("api/[controller]")]
[Authorize]
public class OrdersController : ControllerBase
{
    [HttpPost]
    public string Create() => "ok";

    [HttpGet("{id:int}")]
    public string Get(int id) => "ok";

    [AllowAnonymous]
    [HttpGet("health")]
    public string Health() => "ok";

    [Authorize(Policy = "Admin")]
    [HttpDelete("{id:int}")]
    public string Drop(int id) => "ok";

    [Authorize(Roles = "staff")]
    [HttpPut("{id:int}")]
    public string Edit(int id) => "ok";
}
""",
    })
    st, con, db = _index(tmp_path, root, "ctrl")
    routes = {r["id"] for r in con.execute("select id from nodes where kind='route'")}
    assert "route:POST /api/orders" in routes
    assert "route:GET /api/orders/{id}" in routes
    assert "route:GET /api/orders/health" in routes
    assert "route:DELETE /api/orders/{id}" in routes
    assert _attrs(con, "route:POST /api/orders")["middleware"] == ["Authorize"]
    assert "middleware" not in _attrs(con, "route:GET /api/orders/health")
    assert _attrs(con, "route:DELETE /api/orders/{id}")["middleware"] == ["Authorize", "Authorize(Admin)"]
    assert "Authorize(staff)" in _attrs(con, "route:PUT /api/orders/{id}")["middleware"]
    report = routes_report(GraphStore(db))
    unauth = {i["name"] for i in report["items"] if not i["has_auth"]}
    assert "GET /api/orders/health" in unauth
    assert "POST /api/orders" not in unauth


def test_minimal_apis_mapgroup_and_endpoint_guards(tmp_path):
    root = _write(tmp_path / "min", {
        "App.csproj": WEB,
        "Program.cs": """\
var builder = WebApplication.CreateBuilder(args);
builder.Services.AddAuthorization(o => o.FallbackPolicy = o.DefaultPolicy);
var app = builder.Build();
var api = app.MapGroup("/api");
var books = api.MapGroup("/books");
books.MapGet("/", () => "list");
books.MapGet("/{id:int}", (int id) => "one");
books.MapPost("/", () => "new").RequireAuthorization("Admin").AddEndpointFilter<AuditFilter>();
var open = app.MapGroup("/open");
open.MapGet("/ping", () => "pong");
app.Run();
public class AuditFilter { }
""",
    })
    st, con, db = _index(tmp_path, root, "min")
    routes = {r["id"] for r in con.execute("select id from nodes where kind='route'")}
    assert routes >= {
        "route:GET /api/books", "route:GET /api/books/{id}", "route:POST /api/books",
        "route:GET /open/ping",
    }
    post = _attrs(con, "route:POST /api/books")
    assert "RequireAuthorization(Admin)" in post["middleware"]
    assert "AuditFilter" in post["middleware"]
    assert post.get("fallback_policy") is True
    # fallback is noted, not copied as a guard on the open route
    assert "middleware" not in _attrs(con, "route:GET /open/ping")
    report = routes_report(GraphStore(db))
    unauth = {i["name"] for i in report["items"] if not i["has_auth"]}
    assert "GET /open/ping" in unauth
    assert "POST /api/books" not in unauth


def test_group_require_authorization(tmp_path):
    root = _write(tmp_path / "grp", {
        "App.csproj": WEB,
        "Program.cs": """\
var app = WebApplication.CreateBuilder(args).Build();
var admin = app.MapGroup("/admin");
admin.RequireAuthorization("Admin");
admin.MapGet("/stats", () => "ok");
app.Run();
""",
    })
    _, con, _ = _index(tmp_path, root, "grp")
    assert "RequireAuthorization(Admin)" in _attrs(con, "route:GET /admin/stats")["middleware"]


def test_di_ef_hosted_clients_and_tests(tmp_path):
    root = _write(tmp_path / "full", {
        "App.csproj": WEB,
        "Data.cs": """\
using System.ComponentModel.DataAnnotations.Schema;
using Microsoft.EntityFrameworkCore;

[Table("store_books")]
public class Book { public int Id { get; set; } public int Stock { get; set; } }

public class Order { public int Id { get; set; } }

public class StoreDb : DbContext
{
    public DbSet<Book> Books => Set<Book>();
    public DbSet<Order> Orders => Set<Order>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        modelBuilder.Entity<Order>().ToTable("store_orders");
    }
}

public class BookConfig : IEntityTypeConfiguration<Book>
{
    public void Configure(EntityTypeBuilder<Book> b) { b.ToTable("store_books"); }
}
""",
        "Pricing.cs": """\
public interface IPricing { int Line(int n); }
public class Pricing : IPricing { public int Line(int n) => n; }
""",
        "Orders.cs": """\
public class OrderService
{
    private readonly StoreDb _db;
    private readonly IPricing _pricing;
    public OrderService(StoreDb db, IPricing pricing) { _db = db; _pricing = pricing; }
    public Order Place(Order o)
    {
        var book = _db.Books.Find(1);
        _db.Orders.Add(o);
        _db.SaveChanges();
        return o;
    }
}
""",
        "Sync.cs": """\
public class StockSync : BackgroundService
{
    private readonly StoreDb _db;
    public StockSync(StoreDb db) { _db = db; }
    protected override async Task ExecuteAsync(CancellationToken ct)
    {
        var books = await _db.Books.ToListAsync();
        foreach (var b in books) { b.Stock++; _db.Books.Update(b); }
        await _db.SaveChangesAsync();
    }
}
""",
        "Clients.cs": """\
using System.Net.Http.Json;
using Refit;

public class CatalogClient
{
    private readonly HttpClient _http;
    public CatalogClient(HttpClient http)
    {
        _http = http;
        _http.BaseAddress = new Uri("https://books.example");
    }
    public Task<Book> Get(int id) => _http.GetFromJsonAsync<Book>($"/api/books/{id}");
    public Task Post(Book b) => _http.PostAsJsonAsync("/api/books", b);
}

public interface ICatalogApi
{
    [Get("/books/{id}")]
    Task<Book> Get(int id);
}
""",
        "Program.cs": """\
var builder = WebApplication.CreateBuilder(args);
builder.Services.AddScoped<IPricing, Pricing>();
builder.Services.AddTransient<OrderService>();
builder.Services.AddSingleton<StockSync>();
builder.Services.AddDbContext<StoreDb>();
builder.Services.AddHostedService<StockSync>();
builder.Services.AddHttpClient<CatalogClient>();
var app = builder.Build();
app.MapGet("/api/books", async (StoreDb db) => await db.Books.ToListAsync());
app.Run();
""",
        "tests/ApiTests.cs": """\
using Microsoft.AspNetCore.Mvc.Testing;
using Xunit;

public class ApiTests
{
    [Fact]
    public async Task Lists()
    {
        var factory = new WebApplicationFactory<Program>();
        var client = factory.CreateClient();
        await client.GetAsync("/api/books");
    }

    [Theory]
    [InlineData(1)]
    public void TheoryCase(int n) { }
}

public class NunitTests
{
    [NUnit.Framework.Test]
    public void NunitCase() { }

    [NUnit.Framework.TestCase(1)]
    public void NunitCase2(int n) { }
}

public class MsTests
{
    [TestMethod]
    public void MsCase() { }
}
""",
    })
    st, con, db = _index(tmp_path, root, "full")
    bound = _edges(con, "BOUND_TO")
    assert ("class:IPricing", "class:Pricing") in bound
    injects = _edges(con, "INJECTS")
    assert ("class:OrderService", "class:StoreDb") in injects
    assert ("class:OrderService", "class:IPricing") in injects
    tables = {r[0] for r in con.execute("select id from nodes where kind='table'")}
    assert "table:store_books" in tables
    assert "table:store_orders" in tables
    reads = _edges(con, "READS_TABLE")
    writes = _edges(con, "WRITES_TABLE")
    assert ("method:OrderService.Place", "table:store_books") in reads
    assert ("method:OrderService.Place", "table:store_orders") in writes
    hosted = con.execute(
        "select entry_kind, attrs from nodes where id='method:StockSync.ExecuteAsync'").fetchone()
    assert hosted["entry_kind"] == "scheduled"
    https = {r[0] for r in con.execute("select id from nodes where kind='http'")}
    assert any("GET" in h and "/api/books" in h for h in https)
    assert any(h.startswith("http:GET /books/") or "GET /books/{id}" in h for h in https)
    kinds = {r["id"]: json.loads(r["attrs"] or "{}").get("framework")
             for r in con.execute("select id, attrs from nodes where entry_kind='test'")}
    assert kinds.get("method:ApiTests.Lists") == "xunit"
    assert kinds.get("method:ApiTests.TheoryCase") == "xunit"
    assert kinds.get("method:NunitTests.NunitCase") == "nunit"
    assert kinds.get("method:MsTests.MsCase") == "mstest"
    test_http = _edges(con, "TEST_HTTP")
    assert ("method:ApiTests.Lists", "route:GET /api/books") in test_http


def test_bookstore_aspnet_routes_impact_tests_link(tmp_path):
    st, con, db = _index(tmp_path, SHOP, "bookstore-aspnet")
    assert st["coverage"]["setup"]["frameworks"] == ["aspnetcore"]
    routes = {r["id"] for r in con.execute("select id from nodes where kind='route'")}
    assert routes == {
        "route:GET /api/books", "route:GET /api/books/{id}", "route:GET /api/books/{id}/availability",
        "route:POST /api/books", "route:POST /api/orders", "route:GET /api/orders/{id}",
    }
    assert _attrs(con, "route:POST /api/books")["middleware"] == ["RequireAuthorization(Admin)"]
    assert _attrs(con, "route:POST /api/orders")["middleware"] == ["Authorize"]
    assert "middleware" not in _attrs(con, "route:GET /api/books")
    report = routes_report(GraphStore(db))
    unauth = {i["name"] for i in report["items"] if not i["has_auth"]}
    assert "GET /api/books" in unauth
    assert "POST /api/books" not in unauth
    imp = Q.impact(GraphStore(db), "table:store_books")
    callers = {c["id"] for c in imp["callers"]}
    assert "method:Program.GET_api_books" in callers
    assert "method:Bookstore.Services.OrderService.PlaceAsync" in callers
    assert "method:Bookstore.Sync.StockSync.ExecuteAsync" in callers
    entries = {(e["entry_kind"], e["name"]) for e in imp["entry_points"]}
    assert ("http_route", "GET /api/books") in entries
    assert ("http_route", "POST /api/orders") in entries
    assert ("scheduled", "ExecuteAsync") in entries
    tests = Q.tests_covering(GraphStore(db), "method:Bookstore.Pricing.PricingService.LineTotal")
    assert [t["name"] for t in tests["direct"]] == ["AppliesDiscount"]
    assert tests["direct"][0]["framework"] == "nunit"
    trans = {t["name"]: t for t in tests["transitive"]}
    assert "PlacesOrder" in trans
    kinds = [p["kind"] for p in trans["PlacesOrder"]["path"]]
    assert "TEST_HTTP" in kinds
    bound = _edges(con, "BOUND_TO")
    assert ("class:Bookstore.Pricing.IPricingService", "class:Bookstore.Pricing.PricingService") in bound
    if AND.is_dir():
        adb = tmp_path / "and.db"
        index_project(AND, adb, "bookstore-android")
        out = link(str(db), str(adb), str(tmp_path / "link.db"),
                   backend_name="bookstore-aspnet", frontend_name="bookstore-android")
        assert out["stats"]["endpoints_matched"] >= 3
        pairs = set(sqlite3.connect(tmp_path / "link.db").execute(
            "SELECT src, dst FROM edges WHERE kind='MATCHES_ROUTE'"))
        assert ("http:GET /api/books/", "route:GET /api/books") in pairs
        assert ("http:POST /api/orders/", "route:POST /api/orders") in pairs
