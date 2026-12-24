"""Astro injectRoute, Starlight docs routes, i18n domains / fallback, and Svelte islands."""
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.plugins.astro.integrations import (  # noqa: E402
    read_inject_routes, read_starlight_config, starlight_route,
)
from cg_code_graph.plugins.astro.plugin import read_astro_config  # noqa: E402
from sample import EXTRACTOR_DEPS  # noqa: E402

needs_ts = pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _index(root: Path, name: str):
    from cg_code_graph.indexer import index_project
    d = Path(tempfile.mkdtemp(prefix=f"codegraph-{name}-"))
    db = d / "g.db"
    stats = index_project(root, db, name)
    return db, stats


def _node(db, nid):
    row = sqlite3.connect(db).execute(
        "SELECT name, fqn, entry_kind, file, line, attrs FROM nodes WHERE id=?", (nid,)
    ).fetchone()
    assert row, nid
    return {"name": row[0], "fqn": row[1], "entry_kind": row[2], "file": row[3], "line": row[4],
            "attrs": json.loads(row[5] or "{}")}


def _edges(db, src, kind, dst):
    return sqlite3.connect(db).execute(
        "SELECT line, confidence, attrs FROM edges WHERE src=? AND kind=? AND dst=?", (src, kind, dst)
    ).fetchall()


def _ids(db, kind=None):
    q = "SELECT id FROM nodes" + (" WHERE kind=?" if kind else "")
    args = (kind,) if kind else ()
    return {r[0] for r in sqlite3.connect(db).execute(q, args)}


PKG = {
    "package.json": '{"name": "astro-int", "private": true, "type": "module", "dependencies": {"astro": "^5.0.0"}}',
    "tsconfig.json": '{"compilerOptions": {"target": "es2022", "module": "esnext", "moduleResolution": "bundler", "strict": true}, "include": ["src"]}',
}


def test_read_i18n_domains_fallback_manual(tmp_path):
    (tmp_path / "astro.config.mjs").write_text(
        "export default defineConfig({\n"
        "  site: 'https://example.com',\n"
        "  i18n: {\n"
        "    locales: ['en', 'fr', 'es'],\n"
        "    defaultLocale: 'en',\n"
        "    routing: { prefixDefaultLocale: false, fallbackType: 'rewrite' },\n"
        "    domains: { fr: 'https://fr.example.com', es: 'https://example.es/' },\n"
        "    fallback: { fr: 'es' },\n"
        "  },\n"
        "})\n",
        encoding="utf-8",
    )
    cfg = read_astro_config(tmp_path)
    assert cfg["site"] == "https://example.com"
    assert cfg["locales"] == ["en", "fr", "es"]
    assert cfg["fallback"] == {"fr": "es"}
    assert cfg["fallback_type"] == "rewrite"
    assert cfg["domains"] == {"fr": "https://fr.example.com", "es": "https://example.es"}
    assert cfg["routing_manual"] is False

    (tmp_path / "astro.config.mjs").write_text(
        "export default { i18n: { locales: ['en', 'ja'], defaultLocale: 'en', routing: 'manual' } }\n",
        encoding="utf-8",
    )
    man = read_astro_config(tmp_path)
    assert man["routing_manual"] is True
    assert man["prefix_default_locale"] is False
    assert man["fallback"] == {}
    assert man["domains"] == {}


def test_read_inject_routes_and_starlight(tmp_path):
    _write(tmp_path, {
        "astro.config.mjs": (
            "import starlight from '@astrojs/starlight'\n"
            "import extra from './integrations/extra.mjs'\n"
            "export default defineConfig({\n"
            "  integrations: [\n"
            "    starlight({\n"
            "      title: 'Docs',\n"
            "      sidebar: [\n"
            "        { label: 'Start', slug: 'getting-started' },\n"
            "        { label: 'Guide', link: '/guides/intro/' },\n"
            "        { label: 'Auto', autogenerate: { directory: 'guides' } },\n"
            "      ],\n"
            "    }),\n"
            "    extra(),\n"
            "  ],\n"
            "})\n"
        ),
        "integrations/extra.mjs": (
            "export default function extra() {\n"
            "  return { name: 'extra', hooks: { 'astro:config:setup': ({ injectRoute }) => {\n"
            "    injectRoute({ pattern: '/landing', entrypoint: './src/extra/landing.astro' })\n"
            "    injectRoute({ pattern: '/computed', entrypoint: somePath })\n"
            "  } } }\n"
            "}\n"
        ),
        "package.json": '{"dependencies": {"astro": "^5.0.0", "@astrojs/starlight": "^0.30.0"}}',
    })
    recs = read_inject_routes(tmp_path)
    assert [(r["pattern"], r["entrypoint"], r["file"]) for r in recs] == [
        ("/landing", "./src/extra/landing.astro", "integrations/extra.mjs"),
    ]
    sc = read_starlight_config(tmp_path)
    assert sc is not None and sc.get("title") == "Docs"
    assert isinstance(sc.get("sidebar"), list) and len(sc["sidebar"]) == 3
    assert starlight_route("src/content/docs/index.md", "src/content/docs", [], None, False) == "/"
    assert starlight_route("src/content/docs/getting-started.md", "src/content/docs", [], None, False) == "/getting-started"
    assert starlight_route("src/content/docs/guides/intro.md", "src/content/docs", [], None, False) == "/guides/intro"
    assert starlight_route("src/content/docs/fr/guides/intro.md", "src/content/docs", ["en", "fr"], "en", False) == "/fr/guides/intro"
    assert starlight_route("src/content/docs/en/index.md", "src/content/docs", ["en", "fr"], "en", False) == "/"


INJECT = {
    **PKG,
    "astro.config.mjs": "import extra from './integrations/extra.mjs'\nexport default defineConfig({ integrations: [extra()] })\n",
    "integrations/extra.mjs": (
        "export default function extra() {\n"
        "  return { name: 'extra', hooks: { 'astro:config:setup': ({ injectRoute }) => {\n"
        "    injectRoute({ pattern: '/landing', entrypoint: './src/extra/landing.astro', prerender: true })\n"
        "    injectRoute({ pattern: '/promo/[code]', entrypoint: './src/extra/promo.astro' })\n"
        "  } } }\n"
        "}\n"
    ),
    "src/pages/index.astro": "---\n---\n<a href=\"/landing\">Landing</a>\n",
    "src/extra/landing.astro": "---\nconst title = 'Landing'\n---\n<h1>{title}</h1>\n<a href=\"/\">Home</a>\n",
    "src/extra/promo.astro": "---\nconst { code } = Astro.params\n---\n<p>{code}</p>\n",
}


@needs_ts
def test_inject_route_pages(tmp_path):
    _write(tmp_path, INJECT)
    db, _st = _index(tmp_path, "inject")
    landing = _node(db, "page:src/extra/landing.astro")
    assert landing["name"] == "/landing" and landing["entry_kind"] == "ui_page"
    assert landing["attrs"]["injected"] is True
    assert landing["attrs"]["entrypoint"] == "./src/extra/landing.astro"
    assert landing["attrs"]["prerender"] is True
    promo = _node(db, "page:src/extra/promo.astro")
    assert promo["name"] == "/promo/{code}"
    assert promo["attrs"]["route"] == "/promo/{code}"
    home = "page:src/pages/index.astro"
    nav = _edges(db, home, "NAVIGATES_TO", "page:src/extra/landing.astro")
    assert nav and nav[0][0] == 3
    back = _edges(db, "page:src/extra/landing.astro", "NAVIGATES_TO", home)
    assert back


STARLIGHT = {
    "package.json": '{"name": "star", "private": true, "type": "module", "dependencies": {"astro": "^5.0.0", "@astrojs/starlight": "^0.30.0"}}',
    "tsconfig.json": PKG["tsconfig.json"],
    "astro.config.mjs": (
        "import starlight from '@astrojs/starlight'\n"
        "export default defineConfig({\n"
        "  integrations: [starlight({\n"
        "    title: 'Docs',\n"
        "    sidebar: [\n"
        "      { label: 'Start', slug: 'getting-started' },\n"
        "      { label: 'Intro', link: '/guides/intro/' },\n"
        "      { label: 'Guides', autogenerate: { directory: 'guides' } },\n"
        "    ],\n"
        "  })],\n"
        "})\n"
    ),
    "src/content.config.ts": (
        "import { defineCollection } from 'astro:content'\n"
        "import { docsLoader } from '@astrojs/starlight/loaders'\n"
        "import { docsSchema } from '@astrojs/starlight/schema'\n"
        "export const collections = {\n"
        "  docs: defineCollection({ loader: docsLoader(), schema: docsSchema() }),\n"
        "}\n"
    ),
    "src/content/docs/index.md": "---\ntitle: Home\n---\nWelcome. See [start](/getting-started/).\n",
    "src/content/docs/getting-started.md": "---\ntitle: Start\n---\nStart here. [Intro](/guides/intro/)\n",
    "src/content/docs/guides/intro.md": "---\ntitle: Intro\n---\nIntro page.\n",
}


@needs_ts
def test_starlight_docs_routes_and_sidebar(tmp_path):
    _write(tmp_path, STARLIGHT)
    db, _st = _index(tmp_path, "starlight")
    home = _node(db, "page:src/content/docs/index.md")
    start = _node(db, "page:src/content/docs/getting-started.md")
    intro = _node(db, "page:src/content/docs/guides/intro.md")
    assert home["name"] == "/" and home["entry_kind"] == "ui_page"
    assert start["name"] == "/getting-started" and start["attrs"]["starlight"] is True
    assert intro["name"] == "/guides/intro" and intro["attrs"]["title"] == "Intro"
    docs = _node(db, "table:content:docs")
    assert docs["attrs"]["loader"] == "docsLoader" and docs["attrs"]["entries"] == 3
    assert _edges(db, "page:src/content/docs/getting-started.md", "READS_TABLE", "table:content:docs")
    catch = _node(db, "page:astro:inject:/{slug*}")
    assert catch["attrs"]["injected"] is True and catch["attrs"]["starlight"] is True
    assert _node(db, "page:astro:inject:/404")["attrs"]["pattern"] == "404"
    side = _edges(db, "page:astro:inject:/{slug*}", "NAVIGATES_TO", "page:src/content/docs/getting-started.md")
    assert side, "sidebar slug should navigate to the docs page"
    assert _edges(db, "page:astro:inject:/{slug*}", "NAVIGATES_TO", "page:src/content/docs/guides/intro.md")
    md = _edges(db, "page:src/content/docs/index.md", "NAVIGATES_TO", "page:src/content/docs/getting-started.md")
    assert md
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph import query as Q
    entries = {e["id"] for e in Q.impact(GraphStore(db), "page:src/content/docs/guides/intro.md")["entry_points"]}
    assert "page:src/content/docs/guides/intro.md" in entries or any("guides/intro" in i for i in entries)


I18N = {
    **PKG,
    "astro.config.mjs": (
        "export default defineConfig({\n"
        "  site: 'https://example.com',\n"
        "  output: 'server',\n"
        "  i18n: {\n"
        "    locales: ['en', 'fr', 'es'],\n"
        "    defaultLocale: 'en',\n"
        "    routing: { prefixDefaultLocale: false, fallbackType: 'rewrite' },\n"
        "    domains: { fr: 'https://fr.example.com', es: 'https://example.es' },\n"
        "    fallback: { fr: 'es' },\n"
        "  },\n"
        "})\n"
    ),
    "src/pages/index.astro": "---\n---\n<p>en</p>\n",
    "src/pages/about.astro": "---\n---\n<p>en about</p>\n",
    "src/pages/es/index.astro": "---\n---\n<p>es</p>\n",
    "src/pages/es/about.astro": "---\n---\n<p>es about</p>\n",
    "src/pages/es/only-es.astro": "---\n---\n<p>solo es</p>\n",
    "src/pages/fr/index.astro": "---\n---\n<p>fr</p>\n",
    "src/pages/fr/about.astro": "---\n---\n<p>fr about</p>\n",
}


@needs_ts
def test_i18n_domains_and_fallback(tmp_path):
    _write(tmp_path, I18N)
    db, _st = _index(tmp_path, "i18n")
    fr_about = _node(db, "page:src/pages/fr/about.astro")
    es_about = _node(db, "page:src/pages/es/about.astro")
    en_about = _node(db, "page:src/pages/about.astro")
    assert fr_about["attrs"]["locale"] == "fr"
    assert fr_about["attrs"]["domain"] == "https://fr.example.com"
    assert fr_about["attrs"]["domain_route"] == "/about"
    assert es_about["attrs"]["domain"] == "https://example.es"
    assert es_about["attrs"]["domain_route"] == "/about"
    assert "domain" not in en_about["attrs"]
    assert en_about["attrs"]["locale"] == "en"
    # fr has no only-es page: fallback rewrite from es
    fb = _node(db, "page:astro:fallback:fr:/fr/only-es")
    assert fb["name"] == "/fr/only-es" and fb["entry_kind"] == "ui_page"
    assert fb["attrs"]["fallback"] == "es" and fb["attrs"]["fallback_type"] == "rewrite"
    assert fb["attrs"]["locale"] == "fr"
    edge = _edges(db, "page:astro:fallback:fr:/fr/only-es", "NAVIGATES_TO", "page:src/pages/es/only-es.astro")
    assert edge and json.loads(edge[0][2] or "{}").get("via") == "fallback"
    # existing fr/about is not replaced by a fallback
    assert "page:astro:fallback:fr:/fr/about" not in _ids(db, "page")


MANUAL = {
    **PKG,
    "astro.config.mjs": (
        "export default defineConfig({\n"
        "  i18n: { locales: ['en', 'ja'], defaultLocale: 'en', routing: 'manual',\n"
        "          fallback: { ja: 'en' } },\n"
        "})\n"
    ),
    "src/pages/index.astro": "---\n---\n<p>en</p>\n",
    "src/pages/about.astro": "---\n---\n<p>about</p>\n",
    "src/middleware.ts": "export function onRequest(_c, next) { return next() }\n",
}


@needs_ts
def test_i18n_routing_manual(tmp_path):
    _write(tmp_path, MANUAL)
    db, _st = _index(tmp_path, "manual")
    about = _node(db, "page:src/pages/about.astro")
    assert about["attrs"]["i18n_routing"] == "manual"
    assert about["attrs"]["locale"] == "en"
    # manual routing leaves fallback to middleware: no synthesized fallback pages
    assert not any(i.startswith("page:astro:fallback:") for i in _ids(db, "page"))


SVELTE = {
    "package.json": '{"name": "astro-svelte", "private": true, "type": "module", "dependencies": {"astro": "^5.0.0", "svelte": "^5.0.0", "@astrojs/svelte": "^7.0.0"}}',
    "tsconfig.json": PKG["tsconfig.json"],
    "astro.config.mjs": "import svelte from '@astrojs/svelte'\nexport default defineConfig({ integrations: [svelte()] })\n",
    "src/lib/books.ts": (
        "export async function listBooks() {\n"
        "  const r = await fetch('/api/books/')\n"
        "  return r.json()\n"
        "}\n"
    ),
    "src/lib/cart.svelte.ts": "export const cart = { count: 0 }\nexport function add() { cart.count++ }\n",
    "src/components/Counter.svelte": (
        "<script lang=\"ts\">\n"
        "  import { listBooks } from '../lib/books'\n"
        "  import { add, cart } from '../lib/cart.svelte'\n"
        "  let n = 0\n"
        "  async function load() { n = (await listBooks()).length }\n"
        "  function bump() { n++; add() }\n"
        "</script>\n"
        "<button onclick={bump}>{n} {cart.count}</button>\n"
        "<button onclick={load}>load</button>\n"
    ),
    "src/pages/index.astro": (
        "---\n"
        "import Counter from '../components/Counter.svelte'\n"
        "---\n"
        "<Counter client:load />\n"
        "<Counter client:visible />\n"
        "<Counter client:idle />\n"
        "<Counter client:only=\"svelte\" />\n"
    ),
    "src/pages/api/books.ts": "export function GET() { return new Response('[]') }\n",
}


@needs_ts
def test_svelte_islands_in_astro(tmp_path):
    _write(tmp_path, SVELTE)
    db, stats = _index(tmp_path, "svelte-island")
    page = "page:src/pages/index.astro"
    island = "component:src/components/Counter.svelte"
    assert island in _ids(db)
    rows = sqlite3.connect(db).execute(
        "SELECT line, attrs FROM edges WHERE src=? AND kind='RENDERS' AND dst=? ORDER BY line",
        (page, island),
    ).fetchall()
    clients = [(line, json.loads(attrs or "{}").get("client"), json.loads(attrs or "{}").get("client_value"))
               for line, attrs in rows]
    assert (4, "load", None) in clients
    assert (5, "visible", None) in clients
    assert (6, "idle", None) in clients
    assert (7, "only", "svelte") in clients
    assert _edges(db, island, "CALLS", "function:src/lib/books.ts#listBooks")
    assert _edges(db, island, "CALLS", "function:src/lib/cart.svelte.ts#add")
    http = sqlite3.connect(db).execute(
        "SELECT dst FROM edges WHERE src=? AND kind='HTTP_CALLS'",
        ("function:src/lib/books.ts#listBooks",),
    ).fetchone()
    assert http and http[0].startswith("http:GET /api/books")
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph import query as Q
    reached = Q.impact(GraphStore(db), "function:src/lib/books.ts#listBooks")
    entries = {e["id"] for e in reached["entry_points"]}
    assert page in entries
    cov = stats["coverage"]
    ts = {e["language"]: e for e in cov["languages"]}["typescript"]
    assert ts["by_ext"].get(".svelte") == 1
    assert ".svelte" not in str(cov.get("unsupported") or "")
