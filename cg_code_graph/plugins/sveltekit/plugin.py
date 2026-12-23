"""SvelteKit framework layer (on the TypeScript plugin).

  pages        src/routes/**/+page.svelte (or kit.files.routes) -> page (ui_page)
  layouts      +layout.svelte -> layout (ui_global); pages USES_LAYOUT every enclosing layout
  load         +page.ts / +layout.ts `load` and +page.server.ts / +layout.server.ts `load`:
               the page CALLS them (via load / server-load)
  endpoints    +server.ts GET/POST/.../fallback -> route:<METHOD> <uri>
  actions      +page.server.ts `actions`: default -> POST <uri>, named -> POST <uri>?/<name>
  middleware   hooks.server.ts `handle` (and sequence(...)) -> USES_MIDDLEWARE on every route and page
  aliases      $lib -> src/lib and kit.alias when .svelte-kit/ is missing
  forms        <form method="POST" action="?/name"> -> HTTP_CALLS the action route
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from ...core.plugin import FrameworkPlugin, GraphBuilder, Project
from ..nuxt.plugin import _JS
from ..tsweb.common import HTTP_VERBS, add_route, finish, fw_facts, merge_extractor_cfg, module_of, register, pkg_deps

CONFIG_FILES = ("svelte.config.js", "svelte.config.ts", "svelte.config.mjs", "svelte.config.cjs")
_PAGE_NAMES = ("+page.svelte",)
_LAYOUT_NAMES = ("+layout.svelte",)
_LOAD_UNIVERSAL = ("+page.ts", "+page.js", "+layout.ts", "+layout.js")
_LOAD_SERVER = ("+page.server.ts", "+page.server.js", "+layout.server.ts", "+layout.server.js")
_SERVER = ("+server.ts", "+server.js", "+server.mts", "+server.mjs")
_HOOKS = ("hooks.server.ts", "hooks.server.js", "hooks.server.mts")
_GROUP = re.compile(r"^\(.*\)$")
_REST = re.compile(r"^\[\.\.\.([^\]]+)\]$")
_OPT = re.compile(r"^\[\[([^\]]+)\]\]$")
_PARAM = re.compile(r"^\[([^\]=]+)(?:=[^\]]+)?\]$")
_FORM = re.compile(r"<form\b([^>]*)>", re.I)
_ATTR = re.compile(r"""([:@\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|\{([^}]*)\}|([^\s>]+))""")
_FALLBACK = "fallback"


def _sentinel(v) -> bool:
    return isinstance(v, tuple) and bool(v) and v[0] in ("expr", "bad", "num")


def _config_object(src: str):
    js = _JS(src)
    m = re.search(r"\b(?:defineConfig|export\s+default)\b", src)
    if m:
        js.i = m.end()
        if src[m.start():m.end()].startswith("defineConfig"):
            js._ws()
            if js.i < js.n and js.s[js.i] == "(":
                js.i += 1
    val = js.parse_value()
    if isinstance(val, dict):
        return val
    m = re.search(r"\b(?:const|let|var)\s+config\s*=", src)
    if m:
        js.i = m.end()
        val = js.parse_value()
        return val if isinstance(val, dict) else None
    return None


def read_svelte_config(root) -> dict:
    """Literal svelte.config kit.alias / kit.files. Non-literals keep the defaults."""
    out = {
        "file": None, "routes": "src/routes", "lib": "src/lib",
        "hooks_server": "src/hooks.server", "alias": {},
    }
    root = Path(root)
    path = next((root / f for f in CONFIG_FILES if (root / f).is_file()), None)
    if path is None:
        return out
    out["file"] = path.name
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    val = _config_object(src)
    kit = val.get("kit") if isinstance(val, dict) else None
    if not isinstance(kit, dict):
        return out
    files = kit.get("files") if isinstance(kit.get("files"), dict) else {}
    if isinstance(files.get("routes"), str):
        out["routes"] = files["routes"].strip().lstrip("./").rstrip("/") or "src/routes"
    if isinstance(files.get("lib"), str):
        out["lib"] = files["lib"].strip().lstrip("./").rstrip("/") or "src/lib"
    hooks = files.get("hooks")
    if isinstance(hooks, dict) and isinstance(hooks.get("server"), str):
        out["hooks_server"] = hooks["server"].strip().lstrip("./")
    elif isinstance(hooks, str):
        out["hooks_server"] = hooks.strip().lstrip("./")
    alias = kit.get("alias")
    if isinstance(alias, dict):
        for k, v in alias.items():
            if isinstance(k, str) and isinstance(v, str) and not _sentinel(v):
                out["alias"][k] = v.strip().lstrip("./")
    return out


def sveltekit_paths(root, cfg: dict | None = None) -> dict[str, list[str]]:
    """tsconfig `paths` for `$lib` and `kit.alias`, as absolute targets."""
    root = Path(root)
    cfg = cfg or read_svelte_config(root)
    lib = str(root / cfg["lib"])
    paths = {"$lib": [lib], "$lib/*": [lib + "/*"]}
    for name, target in (cfg.get("alias") or {}).items():
        abs_t = str((root / target).resolve()) if not Path(target).is_absolute() else target
        paths[name] = [abs_t]
        if not name.endswith("/*"):
            paths[name + "/*"] = [abs_t.rstrip("/") + "/*"]
    return paths


def sveltekit_segment(seg: str) -> str | None:
    """One SvelteKit directory segment -> uri segment ('' = dropped group, None = unused)."""
    if _GROUP.match(seg):
        return ""
    m = _REST.match(seg)
    if m:
        return "{%s*}" % m.group(1).split("=")[0]
    m = _OPT.match(seg)
    if m:
        return "{%s?}" % m.group(1).split("=")[0]
    m = _PARAM.match(seg)
    if m:
        return "{%s}" % m.group(1)
    return seg


def sveltekit_route(rel: str, routes_dir: str = "src/routes") -> str | None:
    """`src/routes/(shop)/books/[id]/+page.svelte` -> `/books/{id}`."""
    pre = routes_dir.strip("/") + "/"
    if not rel.startswith(pre) and rel != routes_dir.strip("/"):
        return None
    rest = rel[len(pre):] if rel.startswith(pre) else ""
    parent = str(PurePosixPath(rest).parent)
    if parent in (".", ""):
        return "/"
    segs = []
    for s in parent.split("/"):
        ns = sveltekit_segment(s)
        if ns is None:
            return None
        if ns:
            segs.append(ns)
    return "/" + "/".join(segs)


def _page_name(url: str) -> str:
    return re.sub(r"\{(\w+)\?\}", r"[[\1]]", re.sub(r"\{(\w+)\*\}", r"[...\1]", re.sub(r"\{(\w+)\}", r"[\1]", url)))


def is_sveltekit(root) -> bool:
    root = Path(root)
    deps = pkg_deps(root)
    return "@sveltejs/kit" in deps or any((root / n).exists() for n in CONFIG_FILES)


def is_svelte(root) -> bool:
    """Plain Svelte (components, no SvelteKit routes)."""
    if is_sveltekit(root):
        return False
    return "svelte" in pkg_deps(Path(root))


def _exports(mods, f) -> dict:
    return {e["name"]: e for e in (mods.get(f) or {}).get("exports") or []}


def _node_of(b: GraphBuilder, ex: dict | None, file: str, name: str) -> tuple[str | None, int]:
    if ex:
        nid = ex.get("node")
        if nid and b.has(nid):
            return nid, ex.get("line") or 1
        desc = ex.get("desc") if isinstance(ex.get("desc"), dict) else {}
        for key in ("fn", "node"):
            if desc.get(key) and b.has(desc[key]):
                return desc[key], desc.get("line") or ex.get("line") or 1
    for cand in (f"function:{file}#{name}", f"method:{file}#{name}"):
        if b.has(cand):
            return cand, b.nodes[cand].line or 1
    return None, (ex or {}).get("line") or 1


def _action_handlers(b: GraphBuilder, ex: dict | None, file: str) -> list[tuple[str, str | None, int]]:
    """[(name, node, line)] for `export const actions = { default, checkout }`."""
    if not ex:
        return []
    desc = ex.get("desc") if isinstance(ex.get("desc"), dict) else {}
    obj = desc.get("obj") if isinstance(desc.get("obj"), dict) else {}
    out = []
    if obj:
        for name, val in obj.items():
            if str(name).startswith("..."):
                continue
            nid, line = None, ex.get("line") or 1
            if isinstance(val, dict):
                nid = val.get("fn") or val.get("node")
                line = val.get("line") or line
            if not nid or not b.has(nid):
                nid, line = _node_of(b, None, file, f"actions.{name}")
            out.append((str(name), nid if nid and b.has(nid) else None, line))
        return out
    nid, line = _node_of(b, ex, file, "actions")
    return [("default", nid, line)] if nid else []


def _sequence_fns(desc, nested=False):
    if not isinstance(desc, dict) or desc.get("call") != "sequence":
        return None
    out = []
    for arg in desc.get("args") or []:
        if not isinstance(arg, dict):
            continue
        if arg.get("call") == "sequence" and not nested:
            out.extend(_sequence_fns(arg, True) or [])
        elif arg.get("node"):
            out.append((arg["node"], arg.get("ref") or "handle"))
        elif arg.get("fn"):
            out.append((arg["fn"], arg.get("ref") or "handle"))
    return out


def _handle_fns(ex: dict) -> list[tuple[str, str]]:
    desc = ex.get("desc") if isinstance(ex.get("desc"), dict) else {}
    seq = _sequence_fns(desc)
    if seq is not None:
        return seq
    node = ex.get("node") or desc.get("node") or desc.get("fn")
    if node:
        return [(node, desc.get("ref") or ex.get("name") or "handle")]
    return []


def _form_attrs(attr_text: str) -> dict[str, str]:
    out = {}
    for m in _ATTR.finditer(attr_text or ""):
        out[m.group(1).lower()] = next(g for g in m.groups()[1:] if g is not None)
    if re.search(r"\buse:enhance\b", attr_text or ""):
        out["use:enhance"] = "1"
    return out


def _resolve_action(page_uri: str, action: str | None) -> tuple[str, str]:
    """(method path, action name or ''). `?/checkout` is POST <uri>?/checkout."""
    raw = (action or "").strip()
    if not raw or raw in (".", "./"):
        return page_uri, ""
    if raw.startswith("?/"):
        return f"{page_uri}?/{raw[2:]}", raw[2:]
    if raw.startswith("?"):
        name = raw[1:].lstrip("/")
        return f"{page_uri}?/{name}" if name else page_uri, name
    path = raw.split("?")[0]
    q = raw[len(path):]
    if q.startswith("?/"):
        return f"{path}?/{q[2:]}", q[2:]
    return path or page_uri, ""


class SvelteKitPlugin(FrameworkPlugin):
    name, language = "sveltekit", "typescript"

    def detect(self, project: Project) -> bool:
        return is_sveltekit(project.root)

    def register_hooks(self, ctx) -> None:
        root = ctx.project.root
        cfg = ctx.extractor_cfg
        sc = read_svelte_config(root)
        merge_extractor_cfg(cfg, src_dirs=["src", sc["routes"].split("/")[0] if sc["routes"] else "src"],
                            walk_src=not (root / "tsconfig.json").exists(), allow_js=True)
        extra = [f for f in CONFIG_FILES if (root / f).exists()]
        if extra:
            merge_extractor_cfg(cfg, extra_files=extra)
        cfg["sveltekit"] = {"routes": sc["routes"], "paths": sveltekit_paths(root, sc)}
        register(ctx, self.name)

    def contribute(self, project: Project, b: GraphBuilder, ctx) -> dict:
        sc = read_svelte_config(project.root)
        routes_dir = sc["routes"]
        st = {"pages": 0, "layouts": 0, "endpoints": 0, "actions": 0, "loads": 0, "middleware": 0, "forms": 0}
        F = fw_facts(ctx)
        mods = F.get("modules") or {}
        files = sorted({n.file for n in b.nodes.values() if n.file})
        mw = self._middleware_fns(b, mods, sc, project.root)
        self._rekind(b, routes_dir)

        pages, layouts = [], {}
        for n in b.nodes.values():
            if not n.file or not n.file.endswith(".svelte"):
                continue
            if n.file.endswith("+page.svelte"):
                url = sveltekit_route(n.file, routes_dir)
                if url is None:
                    continue
                n.kind = "page"
                n.name = n.fqn = _page_name(url)
                n.attrs.update(route=n.name, uri=url, framework="sveltekit")
                n.entry_kind = "ui_page"
                pages.append((n.id, n.file, url))
                st["pages"] += 1
            elif n.file.endswith("+layout.svelte"):
                n.kind = "layout"
                n.attrs.update(framework="sveltekit")
                n.entry_kind = "ui_global"
                layouts[str(PurePosixPath(n.file).parent)] = n.id
                st["layouts"] += 1

        route_ids = []
        for f in files:
            name = PurePosixPath(f).name
            if name in _SERVER and (f.startswith(routes_dir + "/") or f.startswith(routes_dir)):
                url = sveltekit_route(f, routes_dir)
                if url is None:
                    continue
                route_ids.extend(self._server(b, mods, f, url, mw, st))
            if name in ("+page.server.ts", "+page.server.js"):
                url = sveltekit_route(f, routes_dir)
                if url is None:
                    continue
                route_ids.extend(self._actions(b, mods, f, url, mw, st))

        for pid, f, url in pages:
            d = PurePosixPath(f).parent
            while True:
                lid = layouts.get(str(d))
                if lid and lid != pid:
                    b.add_edge(pid, lid, "USES_LAYOUT", file=f, line=1, confidence="exact")
                if str(d) in (routes_dir, ".", ""):
                    break
                parent = d.parent
                if parent == d:
                    break
                d = parent
            self._loads(b, mods, pid, f, routes_dir, st)
            for nid, nm in mw:
                if b.has(nid):
                    fn = b.nodes[nid]
                    b.add_edge(pid, nid, "USES_MIDDLEWARE", fn.file or f, fn.line or 1, "heuristic", name=nm)

        self._forms(project, b, pages, st)
        st["middleware"] = len(mw)
        self._note_handle_fetch(b, mods, sc, project.root)
        st.update(finish(project, b, ctx, self.name))
        return st

    def _rekind(self, b: GraphBuilder, routes_dir: str) -> None:
        """Rename component:<+page.svelte> to page:<+page.svelte> when the extractor used the default kind."""
        moves = {}
        for nid, n in list(b.nodes.items()):
            if not n.file or not n.file.endswith(".svelte"):
                continue
            want = None
            if n.file.endswith("+page.svelte"):
                want = "page"
            elif n.file.endswith("+layout.svelte"):
                want = "layout"
            if not want or n.kind == want:
                continue
            new_id = f"{want}:{n.file}"
            moves[nid] = new_id
            n.id = new_id
            n.kind = want
            b.nodes[new_id] = n
            del b.nodes[nid]
        if not moves:
            return
        new_edges = {}
        for key, e in b.edges.items():
            src = moves.get(e.src, e.src)
            dst = moves.get(e.dst, e.dst)
            e.src, e.dst = src, dst
            new_key = (src, dst, e.kind, e.file, e.line) + key[5:]
            new_edges[new_key] = e
        b.edges = new_edges

    def _loads(self, b, mods, pid, page_file, routes_dir, st) -> None:
        d = PurePosixPath(page_file).parent
        dirs = []
        cur = d
        while True:
            dirs.append(cur)
            if str(cur) in (routes_dir, ".", ""):
                break
            if cur.parent == cur:
                break
            cur = cur.parent
        for folder in dirs:
            names = ([n for n in _LOAD_UNIVERSAL if n.startswith("+page")] if folder == d
                     else [n for n in _LOAD_UNIVERSAL if n.startswith("+layout")])
            server = ([n for n in _LOAD_SERVER if n.startswith("+page")] if folder == d
                      else [n for n in _LOAD_SERVER if n.startswith("+layout")])
            for group, via in ((names, "load"), (server, "server-load")):
                for nm in group:
                    f = str(folder / nm) if str(folder) not in (".", "") else nm
                    if f not in mods and not b.has(f"module:{f}"):
                        continue
                    nid, line = _node_of(b, _exports(mods, f).get("load"), f, "load")
                    if nid and b.has(nid):
                        b.add_edge(pid, nid, "CALLS", file=page_file, line=1, confidence="exact", via=via)
                        st["loads"] += 1

    def _server(self, b, mods, f, url, mw, st) -> list[str]:
        ex = _exports(mods, f)
        ids = []
        verbs = list(HTTP_VERBS) + ["FALLBACK"]
        for verb in verbs:
            key = "fallback" if verb == "FALLBACK" else verb
            if key not in ex and verb not in ex:
                continue
            e = ex.get(key) or ex.get(verb)
            nid, line = _node_of(b, e, f, key)
            handlers = [nid] if nid else []
            method = "ANY" if verb == "FALLBACK" else verb
            rid = add_route(b, method, url, handlers, f, line, "sveltekit",
                            "exact" if handlers else "resolved",
                            {"file_route": True, **({"fallback": True} if verb == "FALLBACK" else {})},
                            [(n, nm, "heuristic") for n, nm in mw])
            ids.append(rid)
            st["endpoints"] += 1
        return ids

    def _actions(self, b, mods, f, url, mw, st) -> list[str]:
        ex = _exports(mods, f).get("actions")
        ids = []
        for name, nid, line in _action_handlers(b, ex, f):
            uri = url if name == "default" else f"{url}?/{name}"
            handlers = [nid] if nid else []
            rid = add_route(b, "POST", uri, handlers, f, line, "sveltekit",
                            "exact" if handlers else "resolved",
                            {"file_route": True, "action": name},
                            [(n, nm, "heuristic") for n, nm in mw])
            ids.append(rid)
            st["actions"] += 1
        return ids

    def _middleware_fns(self, b, mods, sc, root: Path) -> list[tuple[str, str]]:
        stem = sc["hooks_server"]
        names = [stem + s for s in (".ts", ".js", ".mts", ".mjs")] if not stem.endswith((".ts", ".js", ".mts", ".mjs")) else [stem]
        names += [f"src/{n}" for n in _HOOKS] + list(_HOOKS)
        seen = []
        for name in names:
            if name in seen:
                continue
            seen.append(name)
            ex = _exports(mods, name).get("handle")
            if not ex:
                continue
            fns = [(nid, nm) for nid, nm in _handle_fns(ex) if nid and b.has(nid)]
            if fns:
                return fns
            nid, _ = _node_of(b, ex, name, "handle")
            if nid:
                return [(nid, "handle")]
        return []

    def _note_handle_fetch(self, b, mods, sc, root: Path) -> None:
        stem = sc["hooks_server"]
        names = [stem + s for s in (".ts", ".js")] if not str(stem).endswith((".ts", ".js")) else [stem]
        names += [f"src/{n}" for n in _HOOKS]
        for name in names:
            ex = _exports(mods, name).get("handleFetch")
            if not ex:
                continue
            nid = f"module:{name}"
            if b.has(nid):
                b.nodes[nid].attrs["handle_fetch"] = True
            fn, _ = _node_of(b, ex, name, "handleFetch")
            if fn and b.has(fn):
                b.nodes[fn].attrs["handle_fetch"] = True
            return

    def _forms(self, project: Project, b: GraphBuilder, pages, st) -> None:
        page_by_file = {f: (pid, url) for pid, f, url in pages}
        for n in list(b.nodes.values()):
            if not n.file or not n.file.endswith(".svelte"):
                continue
            owner = page_by_file.get(n.file)
            if not owner:
                # a component form still posts to the page that renders it: use the component's own route if any
                url = n.attrs.get("uri")
                if not url:
                    continue
                owner = (n.id, url)
            pid, page_uri = owner
            try:
                text = (project.root / n.file).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in _FORM.finditer(text):
                attrs = _form_attrs(m.group(1))
                method = (attrs.get("method") or "GET").upper()
                action = attrs.get("action")
                enhance = "use:enhance" in attrs
                if method == "GET" and not (action and (action.startswith("?") or "?/" in action)):
                    if not enhance:
                        continue
                    method = "POST"
                if method == "GET" and (enhance or (action and str(action).startswith("?"))):
                    method = "POST"
                path, _name = _resolve_action(page_uri, action)
                line = text.count("\n", 0, m.start()) + 1
                key = f"{method} {path}"
                hid = b.add_node("http", key, key, fqn=key, lang="ts",
                                 attrs={"method": method, "path": path, "client": "sveltekit-form",
                                        "origin_kind": "same-origin"})
                b.add_edge(n.id, hid, "HTTP_CALLS", file=n.file, line=line, confidence="exact",
                           client="sveltekit-form", url=action or path)
                st["forms"] += 1
