"""Astro integration routes, Starlight docs pages, and i18n fallback pages.

Literal ``injectRoute({ pattern, entrypoint })`` calls in ``astro.config.*`` and in
local integration files become page nodes. ``@astrojs/starlight`` turns each
``docs`` collection entry into a page, and sidebar ``slug`` / ``link`` values are
navigation sites. Missing locale pages listed in ``i18n.fallback`` become fallback
pages that navigate to the source locale.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from ...core.plugin import GraphBuilder, Project
from ..nuxt.plugin import _JS
from ..tsweb.common import pkg_deps
from .content import _ENTRY_EXT, _blank_comments, _link_sites, frontmatter_lines, read_collections
from .plugin import (
    CONFIG_FILES, _EXTERNAL, _locale_of, _norm_base, _route_token, _sentinel,
)

_INJECT = "injectRoute"
_STARLIGHT = "starlight"
_IMPORT = re.compile(
    r"""(?:import\s+(?:type\s+)?(?:[\w${}\s,*]+)\s+from\s+|require\s*\(\s*)['"](\.[^'"]+)['"]"""
)
_JS_EXT = (".ts", ".js", ".mts", ".mjs", ".cts", ".cjs")
_INTEG_DIRS = ("integrations", "src/integrations")
_MD_KIND = {".md": "md", ".mdx": "mdx", ".mdoc": "md", ".markdown": "md"}


def _line_at(src: str, i: int) -> int:
    return src.count("\n", 0, i) + 1


def _call_objects(src: str, name: str) -> list[tuple[dict, int]]:
    """``name({ ... })`` argument objects with the call's line. Non-object arguments are skipped."""
    out = []
    for m in re.finditer(r"\b" + re.escape(name) + r"\s*\(", src):
        js = _JS(src)
        js.i = m.end()
        js._ws()
        if js.i >= js.n or js.s[js.i] != "{":
            continue
        val = js.parse_value()
        if isinstance(val, dict):
            out.append((val, _line_at(src, m.start())))
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _existing_rel(root: Path, rel: str) -> str | None:
    rel = rel.replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    if rel.startswith("../") or rel.startswith("/"):
        return None
    if (root / rel).is_file():
        return rel
    for ext in _JS_EXT + (".astro",):
        if (root / (rel + ext)).is_file():
            return rel + ext
        if (root / rel / ("index" + ext)).is_file():
            return (rel + "/index" + ext).replace("\\", "/")
    return None


def _resolve_rel(root: Path, src_file: str, spec: str) -> str | None:
    """Resolve a relative import or injectRoute entrypoint. Astro resolves local entrypoints from the project root."""
    spec = spec.strip()
    if not spec.startswith("."):
        return None
    from_root = os.path.normpath(spec).replace("\\", "/")
    hit = _existing_rel(root, from_root)
    if hit:
        return hit
    from_file = os.path.normpath(str(Path(src_file).parent / spec)).replace("\\", "/")
    return _existing_rel(root, from_file)


def _integration_files(root: Path, cfg_file: str | None) -> list[str]:
    """Local files that may call injectRoute: astro.config, its relative imports, integrations/."""
    found: list[str] = []
    seen: set[str] = set()

    def add(rel: str | None) -> None:
        if not rel or rel in seen:
            return
        if rel.startswith("node_modules/") or "/node_modules/" in rel:
            return
        if not (root / rel).is_file():
            return
        seen.add(rel)
        found.append(rel)

    if cfg_file:
        add(cfg_file)
        src = _blank_comments(_read(root / cfg_file))
        for m in _IMPORT.finditer(src):
            add(_resolve_rel(root, cfg_file, m.group(1)))
    for d in _INTEG_DIRS:
        folder = root / d
        if not folder.is_dir():
            continue
        for p in sorted(folder.rglob("*")):
            if p.is_file() and p.suffix.lower() in _JS_EXT:
                add(p.relative_to(root).as_posix())
    return found


def read_inject_routes(root, cfg_file: str | None = None) -> list[dict]:
    """Literal injectRoute({ pattern, entrypoint }) records from config and local integrations."""
    root = Path(root)
    if cfg_file is None:
        cfg_file = next((f for f in CONFIG_FILES if (root / f).is_file()), None)
    out = []
    seen = set()
    for rel in _integration_files(root, cfg_file):
        src = _blank_comments(_read(root / rel))
        for obj, line in _call_objects(src, _INJECT):
            pattern, entry = obj.get("pattern"), obj.get("entrypoint")
            if not isinstance(pattern, str) or _sentinel(pattern):
                continue
            if not isinstance(entry, str) or _sentinel(entry):
                continue
            key = (pattern, entry, rel)
            if key in seen:
                continue
            seen.add(key)
            rec = {"pattern": pattern, "entrypoint": entry, "file": rel, "line": line}
            if isinstance(obj.get("prerender"), bool):
                rec["prerender"] = obj["prerender"]
            out.append(rec)
    return out


def read_starlight_config(root, cfg_file: str | None = None) -> dict | None:
    """Literal ``starlight({ ... })`` config, or ``{}`` when the integration is present without an object."""
    root = Path(root)
    deps = pkg_deps(root)
    if cfg_file is None:
        cfg_file = next((f for f in CONFIG_FILES if (root / f).is_file()), None)
    src = _blank_comments(_read(root / cfg_file)) if cfg_file else ""
    calls = _call_objects(src, _STARLIGHT) if src else []
    present = "@astrojs/starlight" in deps or bool(calls) or bool(re.search(r"\bstarlight\s*\(", src))
    if not present:
        return None
    cfg = dict(calls[0][0]) if calls else {}
    cfg["_line"] = calls[0][1] if calls else 1
    cfg["_file"] = cfg_file
    return cfg


def _starlight_locales(sc: dict) -> tuple[list[str], str | None]:
    raw = sc.get("locales")
    default = sc.get("defaultLocale") if isinstance(sc.get("defaultLocale"), str) else None
    if not isinstance(raw, dict):
        return [], default
    locs = [k for k in raw if isinstance(k, str)]
    if default is None and "root" in raw:
        default = "root"
    elif default is None and locs:
        default = locs[0]
    return locs, default


def _docs_base(root: Path, src_dir: str) -> str:
    cols = read_collections(root, src_dir)
    for c in cols:
        if c.get("loader") == "docsLoader" or c.get("name") == "docs":
            if c.get("base"):
                return c["base"]
    pre = f"{src_dir}/" if src_dir else ""
    return f"{pre}content/docs"


def _docs_entries(root: Path, base: str) -> list[str]:
    folder = root / base
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in _ENTRY_EXT:
            continue
        rel = p.relative_to(root).as_posix()
        parts = Path(rel).relative_to(base).parts
        if any(s.startswith("_") for s in parts):
            continue
        out.append(rel)
    return out


def starlight_route(rel: str, base: str, locales: list[str], default: str | None,
                    prefix_default: bool, slug: str | None = None) -> str:
    """Docs entry path -> `/`, `/guides/intro`, `/fr/guides/intro`."""
    rest = slug.strip("/") if isinstance(slug, str) and slug.strip() else None
    if rest is None:
        under = rel[len(base):].lstrip("/") if rel.startswith(base) else rel
        for ext in _ENTRY_EXT:
            if under.endswith(ext):
                under = under[: -len(ext)]
                break
        segs = [s for s in under.split("/") if s]
        if segs and segs[-1] == "index":
            segs.pop()
        rest_segs = segs
    else:
        rest_segs = [s for s in rest.split("/") if s]
    loc = None
    if locales and rest_segs and rest_segs[0] in locales and rest_segs[0] != "root":
        loc = rest_segs[0]
        rest_segs = rest_segs[1:]
        if rest_segs and rest_segs[-1] == "index":
            rest_segs.pop()
    if loc and not (loc == default and not prefix_default and default != "root"):
        if loc != default or prefix_default:
            rest_segs = [loc] + rest_segs
    return "/" + "/".join(rest_segs) if rest_segs else "/"


def _sidebar_links(items, line: int) -> list[tuple[str, int]]:
    """Literal sidebar slug / link values."""
    out = []
    if not isinstance(items, list):
        return out
    for item in items:
        if isinstance(item, str) and not _sentinel(item):
            path = item if item.startswith("/") else "/" + item.strip("/")
            out.append((path, line))
            continue
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("link"), str):
            link = item["link"]
            if link.startswith("/") and not _EXTERNAL.match(link):
                out.append((link.split("#")[0].split("?")[0], line))
        elif isinstance(item.get("slug"), str):
            slug = item["slug"].strip("/")
            out.append(("/" + slug if slug else "/", line))
        if isinstance(item.get("items"), list):
            out.extend(_sidebar_links(item["items"], line))
        auto = item.get("autogenerate")
        if isinstance(auto, dict) and isinstance(auto.get("directory"), str):
            out.append(("__autogen__:" + auto["directory"].strip("/"), line))
    return out


def _autogen_paths(root: Path, base: str, directory: str, locales: list[str],
                   default: str | None, prefix_default: bool) -> list[str]:
    folder = (root / base / directory) if directory else (root / base)
    if not folder.is_dir():
        return []
    paths = []
    for rel in _docs_entries(root, base):
        under = rel[len(base):].lstrip("/")
        if directory and not (under == directory or under.startswith(directory + "/")):
            continue
        paths.append(starlight_route(rel, base, locales, default, prefix_default))
    return paths


def _page_for_route(b: GraphBuilder, route: str) -> str | None:
    hits = [n.id for n in b.nodes.values()
            if n.kind == "page" and (n.attrs or {}).get("route") == route]
    return hits[0] if len(hits) == 1 else None


def _logical_path(route: str, base: str, locale: str | None) -> str:
    rest = route
    b = _norm_base(base)
    if b and (rest == b or rest.startswith(b + "/")):
        rest = rest[len(b):] or "/"
    segs = [s for s in rest.split("/") if s]
    if locale and segs and segs[0] == locale:
        segs = segs[1:]
    return "/" + "/".join(segs) if segs else "/"


def _locale_route(base: str, locale: str, logical: str, default: str | None, prefix_default: bool) -> str:
    rel = logical if logical.startswith("/") else "/" + logical
    if locale == default and not prefix_default:
        path = rel
    else:
        path = "/" + locale + ("" if rel == "/" else rel)
    b = _norm_base(base)
    if not b:
        return path
    return b if path == "/" else b + path


def _apply_base(route: str, base: str) -> str:
    return _route_token(route, base)


def contribute_inject_routes(project: Project, b: GraphBuilder, ac: dict, st: dict) -> None:
    root = project.root
    base = ac.get("base") or ""
    recs = read_inject_routes(root, ac.get("file"))
    for rec in recs:
        route = _apply_base(rec["pattern"], base)
        entry = rec["entrypoint"]
        local = _resolve_rel(root, rec["file"], entry) if entry.startswith(".") else None
        attrs = {
            "route": route, "uri": route, "framework": "astro",
            "injected": True, "entrypoint": entry, "pattern": rec["pattern"],
        }
        if rec.get("prerender") is not None:
            attrs["prerender"] = rec["prerender"]
        if ac.get("trailing_slash"):
            attrs["trailing_slash"] = ac["trailing_slash"]
        if local:
            key = local
            nid = f"page:{local}"
            if b.has(nid):
                n = b.nodes[nid]
                n.attrs.update({k: v for k, v in attrs.items() if k not in (n.attrs or {}) or k in ("injected", "entrypoint")})
                n.attrs["injected"] = True
                n.entry_kind = n.entry_kind or "ui_page"
            else:
                nid = b.add_node("page", key, name=route, fqn=route, file=local, line=1, lang="ts",
                                 entry_kind="ui_page", attrs=attrs)
            cid = f"component:{local}"
            if b.has(cid) and cid != nid:
                b.add_edge(nid, cid, "RENDERS", rec["file"], rec["line"], "exact", via=["injectRoute"])
            elif local.endswith((".astro", ".md", ".mdx", ".html")):
                pass
            else:
                mid = f"module:{local}"
                if b.has(mid):
                    b.add_edge(nid, mid, "RENDERS", rec["file"], rec["line"], "exact", via=["injectRoute"])
        else:
            nid = b.add_node("page", f"astro:inject:{route}", name=route, fqn=route,
                             file=rec["file"], line=rec["line"], lang="ts",
                             entry_kind="ui_page", attrs=attrs)
        st["injected_routes"] = st.get("injected_routes", 0) + 1
        st["pages"] = st.get("pages", 0) + 1


def contribute_starlight(project: Project, b: GraphBuilder, ac: dict, sites: list, st: dict) -> None:
    sc = read_starlight_config(project.root, ac.get("file"))
    if sc is None:
        return
    root = project.root
    src_dir, base = ac["src_dir"], ac.get("base") or ""
    sl_locs, sl_default = _starlight_locales(sc)
    locales = sl_locs or (ac.get("locales") or [])
    default = sl_default or ac.get("default_locale")
    prefix_default = bool(ac.get("prefix_default_locale"))
    docs_base = _docs_base(root, src_dir)
    cfg_file = sc.get("_file") or ac.get("file") or ""
    line = sc.get("_line") or 1

    # Starlight injects a catch-all and a 404 unless the project already recorded them
    injected = {(r["pattern"], r["entrypoint"]) for r in read_inject_routes(root, ac.get("file"))}
    prerender = sc.get("prerender") if isinstance(sc.get("prerender"), bool) else True
    star_routes = []
    if not sc.get("disable404Route"):
        star_routes.append(("404", "@astrojs/starlight/routes/static/404.astro" if prerender
                            else "@astrojs/starlight/routes/ssr/404.astro"))
    star_routes.append(("[...slug]", "@astrojs/starlight/routes/static/index.astro" if prerender
                        else "@astrojs/starlight/routes/ssr/index.astro"))
    for pattern, entry in star_routes:
        if any(p == pattern or p == "/" + pattern for p, _e in injected):
            continue
        route = _apply_base(pattern if pattern.startswith("/") or pattern.startswith("[") else "/" + pattern, base)
        attrs = {"route": route, "uri": route, "framework": "astro", "injected": True,
                 "entrypoint": entry, "starlight": True, "pattern": pattern}
        nid = b.add_node("page", f"astro:inject:{route}", name=route, fqn=route,
                         file=cfg_file, line=line, lang="ts", entry_kind="ui_page", attrs=attrs)
        st["injected_routes"] = st.get("injected_routes", 0) + 1

    table = "table:content:docs"
    for rel in _docs_entries(root, docs_base):
        if b.has(f"page:{rel}"):
            continue
        text = _read(root / rel)
        fm = frontmatter_lines(text)
        slug = fm.get("slug", ("",))[0] or None
        route = _apply_base(starlight_route(rel, docs_base, locales, default, prefix_default, slug), base)
        kind = _MD_KIND.get(Path(rel).suffix.lower(), "md")
        attrs = {"route": route, "uri": route, "framework": "astro", "markdown": kind,
                 "starlight": True, "collection": "docs"}
        loc = None
        under = rel[len(docs_base):].lstrip("/")
        first = under.split("/", 1)[0] if under else ""
        if locales and first in locales and first != "root":
            loc = first
        elif default and default != "root":
            loc = default if default in locales or not locales else default
        elif locales:
            loc = _locale_of(route, base, [x for x in locales if x != "root"], default if default != "root" else None,
                             prefix_default)
        if loc:
            attrs["locale"] = loc
        if fm.get("title", ("",))[0]:
            attrs["title"] = fm["title"][0]
        if fm.get("draft", ("",))[0] in ("true", "True"):
            attrs["draft"] = True
        nid = b.add_node("page", rel, name=route, fqn=route, file=rel, line=1, lang="ts",
                         entry_kind="ui_page", attrs=attrs)
        if b.has(table):
            b.add_edge(nid, table, "READS_TABLE", rel, 1, "resolved", via="docsLoader")
        sites.extend(_link_sites(text, nid, rel))
        st["starlight_pages"] = st.get("starlight_pages", 0) + 1
        st["pages"] = st.get("pages", 0) + 1

    sidebar = sc.get("sidebar")
    owner = None
    # navigation from the config file: attach to the catch-all inject page when it exists
    catch = _apply_base("/[...slug]", base)
    owner = f"page:astro:inject:{catch}" if b.has(f"page:astro:inject:{catch}") else None
    if owner is None and cfg_file:
        owner = cfg_file  # apply_nav _owner looks up page/component/layout/module by file
    for path, sl_line in _sidebar_links(sidebar, line):
        if path.startswith("__autogen__:"):
            directory = path.split(":", 1)[1]
            for auto in _autogen_paths(root, docs_base, directory, locales, default, prefix_default):
                sites.append({"src": owner, "file": cfg_file, "line": sl_line, "via": "sidebar",
                              "locs": [{"kind": "path", "value": _apply_base(auto, base), "conf": "exact"}]})
            continue
        sites.append({"src": owner, "file": cfg_file, "line": sl_line, "via": "sidebar",
                      "locs": [{"kind": "path", "value": _apply_base(path, base), "conf": "exact"}]})

    # Starlight fallback: a missing locale copy falls back to the default locale page
    if locales and default and default != "root" and not ac.get("routing_manual"):
        by_logical: dict[tuple[str, str], str] = {}
        for n in list(b.nodes.values()):
            if n.kind != "page" or not (n.attrs or {}).get("starlight"):
                continue
            loc = (n.attrs or {}).get("locale")
            route = (n.attrs or {}).get("route")
            if not loc or not isinstance(route, str):
                continue
            by_logical[(loc, _logical_path(route, base, loc if loc != default or prefix_default else None))] = n.id
        default_pages = {logical: nid for (loc, logical), nid in by_logical.items() if loc == default}
        for loc in locales:
            if loc in (default, "root"):
                continue
            for logical, src_id in default_pages.items():
                if (loc, logical) in by_logical:
                    continue
                route = _locale_route(base, loc, logical, default, True)
                nid = b.add_node("page", f"astro:fallback:{loc}:{route}", name=route, fqn=route,
                                 file=cfg_file, line=line, lang="ts", entry_kind="ui_page",
                                 attrs={"route": route, "uri": route, "framework": "astro",
                                        "locale": loc, "fallback": default, "fallback_type": "rewrite",
                                        "starlight": True})
                b.add_edge(nid, src_id, "NAVIGATES_TO", cfg_file, line, "exact", via="fallback")
                st["i18n_fallbacks"] = st.get("i18n_fallbacks", 0) + 1


def contribute_i18n_fallback(project: Project, b: GraphBuilder, ac: dict, st: dict) -> None:
    fallback = ac.get("fallback") or {}
    if not fallback or ac.get("routing_manual"):
        return
    base = ac.get("base") or ""
    default = ac.get("default_locale")
    prefix_default = bool(ac.get("prefix_default_locale"))
    kind = ac.get("fallback_type") or "redirect"
    cfg_file = ac.get("file") or ""
    pages = [n for n in b.nodes.values() if n.kind == "page" and (n.attrs or {}).get("framework") == "astro"]
    by_loc_logical: dict[tuple[str, str], object] = {}
    occupied = set()
    for n in pages:
        route = (n.attrs or {}).get("route")
        loc = (n.attrs or {}).get("locale")
        if not isinstance(route, str):
            continue
        occupied.add(route)
        if loc:
            by_loc_logical[(loc, _logical_path(route, base, loc if (loc != default or prefix_default) else None))] = n
    for loc, dest in fallback.items():
        for (src_loc, logical), src in list(by_loc_logical.items()):
            if src_loc != dest:
                continue
            route = _locale_route(base, loc, logical, default, prefix_default)
            if route in occupied:
                continue
            nid = b.add_node("page", f"astro:fallback:{loc}:{route}", name=route, fqn=route,
                             file=cfg_file, line=1, lang="ts", entry_kind="ui_page",
                             attrs={"route": route, "uri": route, "framework": "astro",
                                    "locale": loc, "fallback": dest, "fallback_type": kind})
            b.add_edge(nid, src.id, "NAVIGATES_TO", cfg_file, 1, "exact", via="fallback")
            occupied.add(route)
            st["i18n_fallbacks"] = st.get("i18n_fallbacks", 0) + 1
            st["pages"] = st.get("pages", 0) + 1


def contribute_integrations(project: Project, b: GraphBuilder, ac: dict, sites: list, st: dict) -> None:
    contribute_inject_routes(project, b, ac, st)
    contribute_starlight(project, b, ac, sites, st)
    contribute_i18n_fallback(project, b, ac, st)
