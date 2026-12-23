"""SvelteKit: .svelte as TypeScript, src/routes pages, endpoints, actions, navigation."""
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
from cg_code_graph.core.detect import detect  # noqa: E402
from cg_code_graph.core.plugin import Project  # noqa: E402
from cg_code_graph.coverage import SUPPORTED, UNSUPPORTED  # noqa: E402
from cg_code_graph.plugins.sveltekit.plugin import (  # noqa: E402
    SvelteKitPlugin, is_svelte, is_sveltekit, sveltekit_route,
)

pytestmark = pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")

EX = ROOT / "examples"
_S: dict = {}

HOME = "page:src/routes/(shop)/+page.svelte"
BOOK = "page:src/routes/(shop)/books/[id]/+page.svelte"
CART = "page:src/routes/cart/+page.svelte"
DOCS = "page:src/routes/docs/[...rest]/+page.svelte"
LAYOUT = "layout:src/routes/+layout.svelte"
CARD = "component:src/lib/components/BookCard.svelte"
LOAD = "function:src/routes/(shop)/books/[id]/+page.ts#load"
COUNT = "function:src/lib/cart.svelte.ts#cartCount"
HEALTH = "function:src/routes/api/health/+server.ts#GET"
HANDLE = "function:src/hooks.server.ts#handle"


def build() -> dict:
    if _S:
        return _S
    from cg_code_graph.indexer import index_project
    from cg_code_graph.link import link
    d = Path(tempfile.mkdtemp(prefix="codegraph-svelte-"))
    _S["stats"] = index_project(EX / "bookstore-svelte", d / "svelte.db", "bookstore-svelte")
    _S["svelte"] = d / "svelte.db"
    index_project(EX / "bookstore-django", d / "dj.db", "bookstore-django")
    _S["dj"] = d / "dj.db"
    _S["linked"] = d / "linked.db"
    link(str(d / "dj.db"), str(d / "svelte.db"), str(d / "linked.db"),
         backend_name="bookstore-django", frontend_name="bookstore-svelte")
    return _S


def db(name="svelte"):
    return sqlite3.connect(build()[name])


def edge(src, kind, dst, name="svelte"):
    r = db(name).execute(
        "SELECT line, confidence, attrs FROM edges WHERE src=? AND kind=? AND dst=?", (src, kind, dst)).fetchone()
    return (r[0], r[1], json.loads(r[2] or "{}")) if r else None


def ids(kind, name="svelte"):
    return {r[0] for r in db(name).execute("SELECT id FROM nodes WHERE kind=?", (kind,))}


def cg(*args):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True)


def test_sveltekit_route():
    assert sveltekit_route("src/routes/(shop)/+page.svelte") == "/"
    assert sveltekit_route("src/routes/(shop)/books/[id]/+page.svelte") == "/books/{id}"
    assert sveltekit_route("src/routes/docs/[...rest]/+page.svelte") == "/docs/{rest*}"
    assert sveltekit_route("src/routes/opt/[[slug]]/+page.svelte") == "/opt/{slug?}"
    assert sveltekit_route("src/routes/m/[id=integer]/+page.svelte") == "/m/{id}"
    assert sveltekit_route("src/routes/cart/+page.svelte") == "/cart"
    assert sveltekit_route("src/routes/api/health/+server.ts") == "/api/health"


def test_detect_and_coverage_exts(tmp_path):
    assert SvelteKitPlugin().detect(Project(EX / "bookstore-svelte", "bookstore-svelte"))
    assert is_sveltekit(EX / "bookstore-svelte")
    assert "sveltekit" in detect(EX / "bookstore-svelte")["frameworks"]
    assert ".svelte" in SUPPORTED["typescript"]
    assert ".svelte" not in UNSUPPORTED
    only = tmp_path / "cfg"
    only.mkdir()
    (only / "svelte.config.js").write_text("export default { kit: {} }\n")
    assert is_sveltekit(only)
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "package.json").write_text(json.dumps({"dependencies": {"svelte": "5.0.0"}}))
    (plain / "App.svelte").write_text("<script>let n = 1</script>\n<p>{n}</p>\n")
    assert is_svelte(plain)
    assert "svelte" in detect(plain)["frameworks"]
    assert "sveltekit" not in detect(plain)["frameworks"]


def test_pages_layouts_routes_and_cli():
    st = build()["stats"]
    ts = {x["language"]: x for x in st["coverage"]["languages"]}["typescript"]
    assert ts["files"] == 12 and ts["status"] == "exact"
    assert st["coverage"]["setup"]["frameworks"] == ["sveltekit"]
    assert st["coverage"]["setup"]["presets"] == ["common", "typescript", "sveltekit"]
    assert ids("page") == {HOME, BOOK, CART, DOCS}
    assert ids("layout") == {LAYOUT}
    routes = ids("route")
    assert "route:GET /api/health" in routes
    assert "route:POST /cart" in routes
    assert "route:POST /cart?/checkout" in routes
    assert edge(HOME, "USES_LAYOUT", LAYOUT)
    assert edge(BOOK, "USES_LAYOUT", LAYOUT)
    assert edge(BOOK, "CALLS", LOAD)[2].get("via") == "load"
    assert edge(HOME, "RENDERS", CARD)
    assert edge("route:GET /api/health", "ROUTES_TO", HEALTH)
    handle = db().execute("SELECT id FROM nodes WHERE file=? AND name=?",
                          ("src/hooks.server.ts", "handle")).fetchone()
    assert handle, "hooks.server.ts handle"
    hid = handle[0]
    assert db().execute(
        "SELECT confidence FROM edges WHERE src=? AND kind='USES_MIDDLEWARE' AND dst=?",
        ("route:GET /api/health", hid)).fetchone()[0] == "heuristic"
    out = cg("routes", "--db", build()["svelte"])
    assert out.returncode == 0, out.stderr
    text = out.stdout
    assert "GET /api/health" in text and "POST /cart" in text and "POST /cart?/checkout" in text
    assert "handle" in text
    pages = cg("search", "", "--kind", "page", "--db", build()["svelte"])
    assert pages.returncode == 0, pages.stderr
    for nid in (HOME, BOOK, CART, DOCS):
        assert nid in pages.stdout


def test_nav_forms_rune_module_and_django_link():
    assert edge(BOOK, "NAVIGATES_TO", CART) or edge(
        "function:src/routes/(shop)/books/[id]/+page.svelte#addToCart", "NAVIGATES_TO", CART)
    # goto lives in the .svelte script; references stay on the page node
    nav = db().execute(
        "SELECT src, attrs FROM edges WHERE kind='NAVIGATES_TO' AND dst=?", (CART,)).fetchall()
    assert nav, "goto('/cart') should navigate to the cart page"
    form = db().execute(
        "SELECT dst FROM edges WHERE src=? AND kind='HTTP_CALLS'", (CART,)).fetchall()
    assert any("?/checkout" in r[0] for r in form)
    assert edge("http:POST /cart?/checkout", "MATCHES_ROUTE", "route:POST /cart?/checkout")
    callers = cg("impact", COUNT, "--db", build()["svelte"])
    assert callers.returncode == 0, callers.stderr + callers.stdout
    assert "cart/+page.svelte" in callers.stdout
    # real line of the cartCount() call in +page.svelte
    line = db().execute(
        "SELECT line FROM edges WHERE dst=? AND kind='CALLS'", (COUNT,)).fetchone()
    assert line and line[0] == 5
    assert edge("http:GET /api/books/{id}", "MATCHES_ROUTE", "route:GET /api/books/{book_id}/", "linked")
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph.query import impact
    imp = impact(GraphStore(build()["linked"]), "table:store_books")
    entries = {(e["entry_kind"], e["id"]) for e in imp["entry_points"]}
    # list_books reads store_books; the book page reaches it through load MATCHES_ROUTE and the cart flow
    assert ("ui_page", HOME) in entries
    assert ("ui_page", BOOK) in entries
    cov = cg("coverage", "--db", build()["svelte"])
    assert cov.returncode == 0, cov.stderr
    assert "sveltekit" in cov.stdout
    assert "typescript" in cov.stdout


def test_svelte_ts_rune_module_is_not_virtual(tmp_path):
    """A real `.svelte.ts` file must stay a module, even beside a `.svelte` of the same stem."""
    from cg_code_graph.indexer import index_project
    (tmp_path / "package.json").write_text(json.dumps({
        "dependencies": {"svelte": "5.0.0", "@sveltejs/kit": "2.0.0"}}))
    (tmp_path / "tsconfig.json").write_text(json.dumps({"compilerOptions": {"allowJs": True}, "include": ["src"]}))
    lib = tmp_path / "src" / "lib"
    lib.mkdir(parents=True)
    (lib / "cart.svelte.ts").write_text("export function cartCount() { return 1 }\n")
    (lib / "cart.svelte").write_text("<script>import { cartCount } from './cart.svelte.ts'\n</script>\n<p>{cartCount()}</p>\n")
    dbp = tmp_path / "g.db"
    index_project(tmp_path, dbp, "rune")
    c = sqlite3.connect(dbp)
    kinds = {r[0]: r[1] for r in c.execute("SELECT id, kind FROM nodes WHERE file LIKE '%cart%'")}
    assert "module:src/lib/cart.svelte.ts" in kinds
    assert kinds["module:src/lib/cart.svelte.ts"] == "module"
    assert any(i.endswith("cart.svelte") for i in kinds)


def test_plain_svelte_index(tmp_path):
    from cg_code_graph.indexer import index_project
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"svelte": "5.0.0"}}))
    (tmp_path / "tsconfig.json").write_text("{}")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "App.svelte").write_text(
        "<script>function save() {}</script>\n<button on:click={save}>x</button>\n")
    dbp = tmp_path / "g.db"
    st = index_project(tmp_path, dbp, "plain")
    assert "svelte" in (st.get("detected") or {}).get("frameworks", {})
    c = sqlite3.connect(dbp)
    row = c.execute("SELECT id FROM nodes WHERE file=?", ("src/App.svelte",)).fetchone()
    assert row and row[0] == "component:src/App.svelte"
