"""`cg brief`: budgeted starting-scope pack. Fixtures are written from scratch in a temp dir."""
import asyncio
import importlib
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from cg_code_graph import brief as B
from cg_code_graph.core.model import Edge, Node
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.link import link_many

ROOT = Path(__file__).resolve().parents[1]


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body).lstrip("\n"), encoding="utf-8")
    return root


SHOP = {
    "shop/__init__.py": "",
    "shop/money.py": '''
        def format_money(amount):
            """Format a money amount for display."""
            return f"${amount:.2f}"

        def format_currency(amount):
            """Format a currency amount with a USD suffix."""
            return f"{amount:.2f} USD"
        ''',
    "shop/orders.py": '''
        from shop.money import format_money

        def place_order(items):
            """Place an order and return the formatted total."""
            total = sum(i["price"] for i in items)
            return {"total": format_money(total), "count": len(items)}
        ''',
    "shop/checkout.py": '''
        from shop.orders import place_order

        def checkout(cart):
            return place_order(cart)

        def checkout_guest(cart):
            return place_order(cart)

        def checkout_member(cart):
            return place_order(cart)
        ''',
    "shop/orders_admin.py": '''
        from shop.orders import place_order

        def admin_place_order(items):
            """Place an order from the admin desk."""
            return place_order(items)

        def cancel_order(order_id):
            return {"cancelled": order_id}
        ''',
    "tests/test_orders.py": '''
        from shop.orders import place_order

        def test_place_order_formats_total():
            assert place_order([{"price": 1.5}])["total"] == "$1.50"
        ''',
}

API = {
    "requirements.txt": "fastapi\n",
    "app/__init__.py": "",
    "app/main.py": '''
        from fastapi import FastAPI

        app = FastAPI()

        @app.post("/orders")
        def create_order():
            return place_order([])

        def place_order(items):
            return {"ok": True, "n": len(items)}
        ''',
}


def build_shop(tmp: Path):
    root = write(tmp / "shop", SHOP)
    db = tmp / "shop.db"
    index_project(root, db, "shop")
    return root, db, GraphStore(db)


def cg_brief(*args, cwd=None):
    return subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "brief", *map(str, args)],
        cwd=cwd or ROOT, capture_output=True, text=True)


def test_single_graph_starting_points_connections_reuse_tests_snippets(tmp_path):
    root, db, st = build_shop(tmp_path)
    res = B.brief(st, "place an order", root=str(root))
    ids = [s["id"] for s in res["starting_points"]]
    assert any("place_order" in i for i in ids), ids
    text = B.render(res)
    assert "## Starting points" in text
    assert "## Connections & impact" in text
    assert "## Must reuse" in text
    assert "## Related tests" in text
    assert "## Snippets" in text
    assert "place_order" in text
    assert "checkout" in text or any(c.get("role") == "caller" for c in res["connections"])
    assert any("test_place_order" in (t.get("name") or "") or "test_orders" in (t.get("file") or "")
               for t in res["tests"]), res["tests"]
    assert res["snippets"] and any("def place_order" in ln[1] for sn in res["snippets"] for ln in sn["lines"])
    reuse_names = " ".join(r.get("name") or "" for r in res["must_reuse"])
    assert "format_money" in reuse_names or "format_currency" in reuse_names, res["must_reuse"]
    assert not any("test_place_order" in i for i in ids)
    assert len(text.splitlines()) <= res["budget"]["limit"]
    assert res["budget"]["used"] == len(text.splitlines())


def test_files_and_symbols_seeds(tmp_path):
    root, db, st = build_shop(tmp_path)
    res = B.brief(st, "unrelated widgets", files="shop/orders.py", symbols="checkout", root=str(root))
    ids = [s["id"] for s in res["starting_points"]]
    assert any("place_order" in i for i in ids), ids
    assert any("checkout" in i for i in ids), ids
    reasons = " ".join(s.get("reason") or "" for s in res["starting_points"])
    assert "seed file" in reasons and "seed symbol" in reasons
    globbed = B.brief(st, "order", files=["shop/*.py"], root=str(root))
    assert any("place_order" in s["id"] or "checkout" in s["id"] for s in globbed["starting_points"])


def test_max_lines_budget_and_no_snippets(tmp_path):
    root, db, st = build_shop(tmp_path)
    full = B.brief(st, "place an order", root=str(root), max_lines=200)
    tight = B.brief(st, "place an order", root=str(root), max_lines=20)
    text = B.render(tight)
    assert len(text.splitlines()) <= 20
    assert tight["budget"]["used"] <= 20
    assert tight["budget"]["limit"] == 20
    assert any(tight["omitted"].values()), (tight["omitted"], text)
    assert "## Truncation" in text
    assert "expand:" in text
    assert tight["followups"]
    mapped = B.brief(st, "place an order", root=str(root), include_snippets=False)
    mapped_text = B.render(mapped)
    assert mapped["snippets"] == []
    assert "## Snippets" not in mapped_text
    assert len(B.render(full).splitlines()) <= 200


def test_json_cli_and_nothing_matched(tmp_path):
    root, db, st = build_shop(tmp_path)
    proc = cg_brief("place an order", "--db", db, "--root", root, "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["task"] == "place an order"
    assert data["starting_points"]
    assert "connections" in data and "must_reuse" in data and "tests" in data
    text = cg_brief("place an order", "--db", db, "--root", root, "--no-snippets", "--max-lines", "40")
    assert text.returncode == 0, text.stderr
    assert "## Snippets" not in text.stdout
    assert len(text.stdout.splitlines()) <= 40
    miss = B.brief(st, "zzqx frobnicate", root=str(root))
    assert miss["starting_points"] == []
    assert "nothing matched" in B.render(miss)
    bad = cg_brief("--db", db)
    assert bad.returncode == 2


def _linked(tmp: Path):
    api_root = write(tmp / "api", API)
    api_db = tmp / "api.db"
    index_project(api_root, api_db, "api")
    web_root = write(tmp / "web", {
        "src/orders.py": '''
            def load_orders():
                return "/orders"
            ''',
    })
    web_db = tmp / "web.db"
    st = GraphStore.create(web_db)
    st.write(
        [
            Node(id="function:load_orders", kind="function", name="load_orders", fqn="load_orders",
                 file="src/orders.py", line=1, end_line=2, lang="python"),
            Node(id="http:POST /orders", kind="http", name="POST /orders", file="src/orders.py", line=2,
                 lang="python", attrs={"method": "POST", "path": "/orders", "origin_kind": "api"}),
        ],
        [Edge("function:load_orders", "http:POST /orders", "HTTP_CALLS", file="src/orders.py", line=2)],
    )
    st.set_meta(project="web", root=str(web_root), languages=["python"], stats={})
    st.db.close()
    linked = tmp / "linked.db"
    link_many([("api", str(api_db), "backend"), ("web", str(web_db), "frontend")], str(linked))
    return api_root, web_root, linked


def test_linked_graph_cross_repo(tmp_path):
    api_root, web_root, linked = _linked(tmp_path)
    st = GraphStore(linked)
    assert (st.meta() or {}).get("repos")
    res = B.brief(st, "create order", symbols="place_order", root=str(tmp_path))
    text = B.render(res)
    assert res["repos"]
    assert any("place_order" in s["id"] or "create_order" in s["id"] or "order" in (s.get("name") or "")
               for s in res["starting_points"]), res["starting_points"]
    roles = {c.get("role") for c in res["connections"]}
    names = " ".join(str(c.get("name") or "") + str(c.get("id") or "") for c in res["connections"])
    assert "route" in roles or "cross_repo" in roles or "/orders" in names or "POST /orders" in text
    # snippets resolve through the member checkout of a linked graph
    snip = B.brief(st, "place_order", symbols="place_order", root=str(api_root))
    if snip["snippets"]:
        assert any(sn["lines"] for sn in snip["snippets"])


@pytest.fixture
def mcp():
    from cg_code_graph import mcp_server as M
    yield M
    importlib.reload(M)


def test_mcp_brief_single_and_registry(mcp, tmp_path, monkeypatch):
    root, db, _st = build_shop(tmp_path / "one")
    mcp.configure(single_db=str(db))
    out = mcp.brief(task="place an order")
    assert "Starting points" in out and "place_order" in out
    structured = mcp.brief.structured(task="place an order")
    assert "completeness" in structured
    js = mcp.brief(query="place an order", json=True, include_snippets=False)
    data = json.loads(js)
    assert data["starting_points"] and data["snippets"] == []

    api_root, web_root, linked = _linked(tmp_path / "link")
    shop_root, shop_db, _ = build_shop(tmp_path / "regshop")
    reg = tmp_path / "registry.yaml"
    reg.write_text(
        "default: shop\nrepos:\n"
        f"  shop:\n    root: {shop_root}\n    db: {shop_db}\n"
        f"  workspace:\n    root: {api_root}\n    db: {linked}\n",
        encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["cg-mcp", "--registry", str(reg)])
    monkeypatch.setattr(mcp.server, "run", lambda *a, **k: None)
    mcp.main(["--registry", str(reg)])
    tools = {t.name: t for t in asyncio.run(mcp.server.list_tools())}
    assert "brief" in tools
    assert "repo" in (tools["brief"].input_schema.get("properties") or {})
    shop_out = mcp.brief(task="place an order", repo="shop")
    assert "place_order" in shop_out
    linked_out = mcp.brief(task="create order", symbols=["place_order"], repo="workspace")
    assert "brief" in linked_out.lower() or "Starting points" in linked_out
    unknown = mcp.brief(task="place an order", repo="nope")
    assert "unknown repo" in unknown


def test_mcp_brief_json_no_match_is_pure_json(mcp, tmp_path):
    root, db, _st = build_shop(tmp_path / "miss")
    mcp.configure(single_db=str(db))
    js = mcp.brief(task="zzqx frobnicate", json=True)
    assert not js.startswith("brief:")
    data = json.loads(js)
    assert data["starting_points"] == []
    text = mcp.brief(task="zzqx frobnicate")
    assert text.startswith("brief: nothing matched")
