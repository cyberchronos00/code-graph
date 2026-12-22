"""Origin-aware route matching (#185, #213)."""
import json
import sqlite3

from cg_code_graph.core.model import Edge, Node
from cg_code_graph.core.store import GraphStore
from cg_code_graph.link import link_many, match_endpoint, suffix_candidates, write_match_report


def test_suffix_keeps_leading_literals():
    routes = [{"id": "route:POST /payments/{paymentId}/status", "method": "POST",
               "uri": "/payments/{paymentId}/status",
               "uris": [("uri", "/payments/{paymentId}/status")]}]
    assert suffix_candidates("/status", routes) == []
    res = match_endpoint("POST", "/status", routes, "env", "{env.DELIVERY_BASE_URL}")
    assert not res["matched"]
    base = [{"id": "route:GET /v1/orders", "method": "GET", "uri": "/v1/orders",
             "uris": [("uri", "/v1/orders")]}]
    hit = match_endpoint("GET", "/orders", base, "unknown")
    assert hit["matched"] and hit["matched"][0]["route"] == "route:GET /v1/orders"


def test_other_origin_is_external(tmp_path):
    pay = tmp_path / "payments.db"
    api = tmp_path / "api.db"
    st = GraphStore.create(pay)
    st.write([Node(id="route:POST /payments/{paymentId}/status", kind="route", name="status", file="r.py", line=1,
                   attrs={"uri": "/payments/{paymentId}/status", "method": "POST"})], [])
    st.db.close()
    st = GraphStore.create(api)
    st.write([
        Node(id="function:send", kind="function", name="send", file="c.py", line=1),
        Node(id="http:POST /status", kind="http", name="POST /status", file="c.py", line=4,
             attrs={"method": "POST", "path": "/status", "origin_kind": "env",
                    "origin": "{env.DELIVERY_BASE_URL}",
                    "base": {"placeholder": "{env.DELIVERY_BASE_URL}"}}),
    ], [Edge("function:send", "http:POST /status", "HTTP_CALLS", file="c.py", line=4)])
    st.db.close()
    res = link_many([("api", str(api), "both"), ("payments", str(pay), "both")], str(tmp_path / "ws.db"))
    rows = [r for r in res["results"] if r["endpoint"].endswith("http:POST /status")]
    assert rows and not rows[0]["matched"]
    assert rows[0]["reason"] == "external (other origin)"


def test_generic_config_origins_name_no_service():
    """runtimeConfig / Vite / server-style base names are generic; `_` and camelCase separate like `-`."""
    from cg_code_graph.link import repos_for_origin
    servers = ["orders-api", "shop-api"]
    for generic in ("{runtimeConfig.SERVER_API_URL}", "{runtimeConfig.public.apiBase}", "{env.VITE_API_BASE_URL}",
                    "{env.NUXT_PUBLIC_BACKEND_URL}"):
        assert repos_for_origin(generic, servers) is None, generic
    assert repos_for_origin("{env.ORDERS_API_URL}", servers) == ["orders-api"]
    assert repos_for_origin("{runtimeConfig.public.shopApiBase}", servers) == ["shop-api"]
    assert repos_for_origin("https://orders-api.internal/v1", servers) == ["orders-api"]
    assert repos_for_origin("{env.PAYMENTS_URL}", servers) == []


def test_origin_with_a_matched_call_is_not_external(tmp_path):
    """A client's origin that matched a linked server for one call is that backend: its unmatched calls stay
    unmatched for their own reason, not `external (other origin)`."""
    srv = tmp_path / "srv.db"
    web = tmp_path / "web.db"
    st = GraphStore.create(srv)
    st.write([Node(id="route:GET /books", kind="route", name="books", file="r.py", line=1,
                   attrs={"uri": "/books", "method": "GET"})], [])
    st.db.close()
    st = GraphStore.create(web)
    calls = []
    nodes = [Node(id="function:load", kind="function", name="load", file="c.ts", line=1)]
    for i, path in enumerate(("/books", "/session")):
        nid = f"http:GET {path}"
        nodes.append(Node(id=nid, kind="http", name=f"GET {path}", file="c.ts", line=2 + i,
                          attrs={"method": "GET", "path": path, "origin_kind": "env", "origin": "{env.SHELF_URL}",
                                 "base": {"placeholder": "{env.SHELF_URL}"}}))
        calls.append(Edge("function:load", nid, "HTTP_CALLS", file="c.ts", line=2 + i))
    st.write(nodes, calls)
    st.db.close()
    res = link_many([("web", str(web), "both"), ("srv", str(srv), "both")], str(tmp_path / "ws.db"))
    by = {r["endpoint"].split(":", 1)[-1]: r for r in res["results"] if "http:" in r["endpoint"]}
    books = next(r for k, r in by.items() if k.endswith("/books"))
    session = next(r for k, r in by.items() if k.endswith("/session"))
    assert books["matched"]
    assert not session["matched"] and session["reason"] != "external (other origin)"


def _save(path, nodes, edges):
    st = GraphStore.create(path)
    st.write(nodes, edges)
    st.db.close()


def _route(method, uri, handler):
    rid = f"route:{method} {uri}"
    return (
        [Node(id=rid, kind="route", name=f"{method} {uri}", file="routes.py", line=1,
              attrs={"uri": uri, "method": method})],
        [Edge(rid, handler, "ROUTES_TO", file="routes.py", line=1)],
    )


def _http(method, path, origin="{env.API_BASE_URL}"):
    nid = f"http:{method} {path}"
    return Node(id=nid, kind="http", name=f"{method} {path}", file="client.ts", line=2,
                attrs={"method": method, "path": path, "origin_kind": "env", "origin": origin,
                       "base": {"placeholder": origin}})


def _client_graph(path, calls, origin="{env.API_BASE_URL}"):
    nodes = [Node(id="function:load", kind="function", name="load", file="client.ts", line=1)]
    edges = []
    for i, (method, route) in enumerate(calls):
        node = _http(method, route, origin)
        nodes.append(node)
        edges.append(Edge("function:load", node.id, "HTTP_CALLS", file="client.ts", line=2 + i))
    _save(path, nodes, edges)


def _server_graph(path, routes):
    nodes, edges = [], []
    for method, uri in routes:
        handler = f"function:h_{method}_{uri.strip('/').replace('/', '_').replace('{', '').replace('}', '')}"
        ns, es = _route(method, uri, handler)
        nodes.extend(ns)
        nodes.append(Node(id=handler, kind="function", name=handler.split(":", 1)[1], file="routes.py", line=2))
        edges.extend(es)
    _save(path, nodes, edges)


def _by_path(res):
    out = {}
    for row in res["results"]:
        ep = row["endpoint"]
        path = ep.split(" ", 1)[-1] if " " in ep else ep
        out[path] = row
    return out


def _match_edges(db):
    con = sqlite3.connect(db)
    rows = con.execute("SELECT src, dst, attrs FROM edges WHERE kind='MATCHES_ROUTE'").fetchall()
    con.close()
    return [(src, dst, json.loads(attrs or "{}")) for src, dst, attrs in rows]


def test_generic_origin_learns_owner_from_agreeing_exact_matches(tmp_path):
    """Exact matches of a generic origin that all land in one backend settle that origin's suffix calls there."""
    orders = tmp_path / "orders-api.db"
    billing = tmp_path / "billing-api.db"
    web = tmp_path / "shop-web.db"
    _server_graph(orders, [("GET", "/orders/{id}"), ("GET", "/api/carts")])
    _server_graph(billing, [("GET", "/api/carts"), ("GET", "/invoices/{id}")])
    _client_graph(web, [("GET", "/orders/{id}"), ("GET", "/carts")])
    out = tmp_path / "ws.db"
    res = link_many([("shop-web", str(web), "frontend"),
                     ("orders-api", str(orders), "backend"),
                     ("billing-api", str(billing), "backend")], str(out))
    by = _by_path(res)
    orders_hit = by["/orders/{id}"]
    carts = by["/carts"]
    assert orders_hit["matched"] and len(orders_hit["matched"]) == 1
    assert orders_hit["matched"][0]["confidence"] in ("exact", "resolved")
    assert carts["matched"] and len(carts["matched"]) == 1
    assert "orders-api" in carts["matched"][0]["route"]
    assert "billing-api" not in carts["matched"][0]["route"]
    assert carts["origin_owner"] == "learned"
    assert carts["origin_owner_repo"] == "orders-api"
    assert orders_hit["origin_owner"] == "learned"
    learned = [row for row in res["stats"].get("origin_owners") or [] if row["how"] == "learned"]
    assert learned and learned[0]["owner"] == "orders-api" and learned[0]["client"] == "shop-web"
    assert learned[0]["origin"] == "{env.API_BASE_URL}"
    edges = _match_edges(out)
    cart_edges = [e for e in edges if e[0].endswith("/carts") or e[0].endswith("GET /carts")]
    assert cart_edges and cart_edges[0][2].get("origin_owner") == "learned"
    assert cart_edges[0][2].get("origin_owner_repo") == "orders-api"
    write_match_report(res, str(tmp_path / "link"))
    report = (tmp_path / "link.md").read_text()
    assert "origin owner: learned" in report


def test_generic_origin_exact_matches_on_two_backends_learn_nothing(tmp_path):
    orders = tmp_path / "orders-api.db"
    billing = tmp_path / "billing-api.db"
    web = tmp_path / "shop-web.db"
    _server_graph(orders, [("GET", "/orders/{id}"), ("GET", "/api/carts")])
    _server_graph(billing, [("GET", "/invoices/{id}"), ("GET", "/api/carts")])
    _client_graph(web, [("GET", "/orders/{id}"), ("GET", "/invoices/{id}"), ("GET", "/carts")])
    res = link_many([("shop-web", str(web), "frontend"),
                     ("orders-api", str(orders), "backend"),
                     ("billing-api", str(billing), "backend")], str(tmp_path / "ws.db"))
    by = _by_path(res)
    assert by["/orders/{id}"]["matched"] and by["/invoices/{id}"]["matched"]
    carts = by["/carts"]
    assert not carts["matched"]
    assert "ambiguous" in (carts.get("reason") or "")
    assert carts.get("origin_owner") != "learned"
    assert not any(row.get("how") == "learned" for row in res["stats"].get("origin_owners") or [])


def test_generic_origin_with_no_exact_match_learns_nothing(tmp_path):
    orders = tmp_path / "orders-api.db"
    billing = tmp_path / "billing-api.db"
    web = tmp_path / "shop-web.db"
    _server_graph(orders, [("GET", "/api/carts")])
    _server_graph(billing, [("GET", "/api/carts")])
    _client_graph(web, [("GET", "/carts")])
    res = link_many([("shop-web", str(web), "frontend"),
                     ("orders-api", str(orders), "backend"),
                     ("billing-api", str(billing), "backend")], str(tmp_path / "ws.db"))
    carts = _by_path(res)["/carts"]
    assert not carts["matched"]
    assert "ambiguous" in (carts.get("reason") or "")
    assert carts.get("origin_owner") != "learned"
    assert not any(row.get("how") == "learned" for row in res["stats"].get("origin_owners") or [])


def test_single_backend_generic_origin_is_unchanged(tmp_path):
    orders = tmp_path / "orders-api.db"
    web = tmp_path / "shop-web.db"
    _server_graph(orders, [("GET", "/orders/{id}"), ("GET", "/api/carts")])
    _client_graph(web, [("GET", "/orders/{id}"), ("GET", "/carts")])
    res = link_many([("shop-web", str(web), "frontend"),
                     ("orders-api", str(orders), "backend")], str(tmp_path / "ws.db"))
    by = _by_path(res)
    assert by["/orders/{id}"]["matched"]
    carts = by["/carts"]
    assert carts["matched"] and len(carts["matched"]) == 1
    assert carts["matched"][0]["confidence"] == "heuristic"
    assert "origin_owner" not in carts
    assert "origin_owners" not in res["stats"]
