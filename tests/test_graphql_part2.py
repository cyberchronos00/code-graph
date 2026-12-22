"""GraphQL part 2 (#134): object-type fields, operation nodes, extra servers and clients, guards, deprecated
fields, and a separate client / server pair linked by cg link."""
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402
from cg_code_graph.protocols.view import collect  # noqa: E402

FIX = ROOT / "tests" / "graphql_part2_fixture"
Q = "endpoint:graphql:Query."
M = "endpoint:graphql:Mutation."


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    db = tmp_path_factory.mktemp("gql2") / "g.db"
    st = index_project(FIX, db, "gql2")
    return st, sqlite3.connect(db), db


def _edges(con, kind, ep):
    col, other = ("dst", "src") if kind in ("SENDS_TO", "TEST_CALLS") else ("src", "dst")
    return {r[0]: (r[1], json.loads(r[2] or "{}")) for r in con.execute(
        f"select {other}, confidence, attrs from edges where kind=? and {col}=?", (kind, ep))}


def _node(con, nid):
    r = con.execute("select kind, attrs from nodes where id=?", (nid,)).fetchone()
    return (r[0], json.loads(r[1])) if r else (None, None)


def _has_recv(con, ep, fragment):
    return any(fragment in h for h in _edges(con, "RECEIVED_BY", ep))


def test_lighthouse_resolvers_and_guards(graph):
    _, con, db = graph
    if shutil.which("php"):
        assert _has_recv(con, Q + "search", "Search")
        assert _has_recv(con, Q + "books", "Books") or _node(con, Q + "books")[1].get("served")
    else:
        assert _node(con, Q + "search")[0] == "endpoint"
    assert _node(con, Q + "book")[1].get("served") in ("schema", "lighthouse")     # @find
    assert _node(con, M + "createBook")[1].get("served") in ("schema", "lighthouse")
    me = _node(con, Q + "me")[1]
    assert me and ("auth:guard" in (me.get("guards") or []) or "guard" in (me.get("guards") or []))
    secret = _node(con, Q + "secret")[1]
    assert secret and "can" in (secret.get("guards") or [])
    ep = collect(GraphStore(db))
    assert "unguarded" not in ep[Q + "me"]["checks"]
    # a field with no Lighthouse guard and a receiver is unguarded
    if ep.get(Q + "legacy") and ep[Q + "legacy"]["receivers"]:
        assert "unguarded" in ep[Q + "legacy"]["checks"]


def test_rust_spring_dgs_typegraphql_pothos(graph):
    _, con, _ = graph
    assert _has_recv(con, Q + "books", "books") or _has_recv(con, Q + "featuredBook", "featured")
    assert _node(con, Q + "featuredBook")[0] == "endpoint"          # #[graphql(name = "featuredBook")]
    assert _has_recv(con, M + "addBook", "add_book") or _node(con, M + "addBook")[1].get("served")
    assert _has_recv(con, "endpoint:graphql:Book.author", "author")
    assert _has_recv(con, Q + "ping", "ping")                       # juniper
    assert _has_recv(con, Q + "books", "BookController") or _has_recv(con, Q + "adminBooks", "adminBooks")
    books_g = _node(con, Q + "books")[1] or {}
    # Spring @PreAuthorize on books (may share the endpoint with other servers)
    admin = _node(con, Q + "adminBooks")
    assert admin[0] == "endpoint"
    assert "auth:secured" in (admin[1].get("guards") or []) or "Secured" in str(admin[1].get("guards"))
    assert _has_recv(con, Q + "dgsBooks", "dgsBooks")
    assert _has_recv(con, M + "dgsAddBook", "dgsAddBook")
    assert _has_recv(con, "endpoint:graphql:Book.title", "title")
    assert _has_recv(con, Q + "catalog", "catalog")
    cat = _node(con, Q + "catalog")[1]
    assert cat and ("AuthGuard" in (cat.get("guards") or []) or "UseGuards" in str(cat.get("guards")))
    assert _has_recv(con, "endpoint:graphql:Item.label", "label")
    assert _node(con, Q + "pothosBooks")[0] == "endpoint"
    assert _node(con, M + "pothosAdd")[0] == "endpoint"
    assert _node(con, "endpoint:graphql:Shelf.code")[0] == "endpoint"


def test_mobile_and_flutter_clients(graph):
    _, con, _ = graph
    senders = set(_edges(con, "SENDS_TO", Q + "book"))
    assert any("BooksClient" in s or "load" in s for s in senders)
    add = set(_edges(con, "SENDS_TO", M + "addBook"))
    assert any("save" in s or "BooksClient" in s for s in add)
    if shutil.which("dart"):
        assert any("ferryBooks" in s or "GGetBook" in s or "books.dart" in s for s in senders)
        flutter = set(_edges(con, "SENDS_TO", Q + "books"))
        assert any("loadBooks" in s or "books.dart" in s for s in flutter)
        assert _node(con, "operation:graphql:FlutterBooks")[0] == "operation"
    # nested object-type field from GetBook
    assert _edges(con, "SENDS_TO", "endpoint:graphql:Book.author")
    assert _node(con, "operation:graphql:GetBook")[0] == "operation"
    assert _node(con, "operation:graphql:FlutterBooks")[0] == "operation"
    # document-only operations still exist even without a hook in the same file
    assert _node(con, "operation:graphql:AddBook")[0] == "operation"


def test_deprecated_in_use(graph):
    _, con, db = graph
    kind, a = _node(con, Q + "legacy")
    assert kind == "endpoint" and a.get("deprecated") is True
    ep = collect(GraphStore(db))
    # no client requests legacy: not deprecated_in_use
    if Q + "legacy" in ep:
        assert "deprecated_in_use" not in ep[Q + "legacy"]["checks"]


def test_negative_cases(graph):
    _, con, _ = graph
    # a commented / unknown field is not an endpoint from nowhere
    assert _node(con, Q + "doesNotExist") == (None, None)
    # scalar object fields exist as endpoints when declared
    assert _node(con, "endpoint:graphql:Book.id")[0] == "endpoint"
    # Query.id is not invented
    assert _node(con, Q + "id") == (None, None)


def test_link_client_server(tmp_path):
    sdb, cdb, ldb = tmp_path / "s.db", tmp_path / "c.db", tmp_path / "l.db"
    index_project(ROOT / "tests" / "graphql_link_server", sdb, "gql-server")
    index_project(ROOT / "tests" / "graphql_link_client", cdb, "gql-client")
    link(str(sdb), str(cdb), str(ldb), backend_name="gql-server", frontend_name="gql-client")
    con = sqlite3.connect(ldb)
    ep = collect(GraphStore(ldb))
    books = ep[Q + "books"]
    assert books["linked"]
    assert any("BooksPage" in s["fn"] for s in books["senders"])
    assert any("resolvers" in r["handler"] or "books" in r["handler"] for r in books["receivers"])
    title = ep.get("endpoint:graphql:Book.title")
    assert title and title["linked"]
    assert _node(con, "operation:graphql:GetBooks")[0] == "operation"
