"""Go web framework plugin on the Go language layer.

Routes: net/http (`HandleFunc` / `Handle`, Go 1.22 patterns, `StripPrefix`), Gin, Echo, Chi
(`Route` / `Group` / `With` / `Mount`). Guards from `Use`, `With` and group arguments.
Wire `wire.Build` and fx `fx.Provide` emit `BOUND_TO`. GORM model calls and sqlc query files
emit `READS_TABLE` / `WRITES_TABLE`. Cobra commands and `cron.AddFunc` are entry points.
`http.Get` / `Post` / `NewRequest` and resty are HTTP clients. `httptest` requests become
`TEST_HTTP`.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from ...core.model import EXACT, HEURISTIC, RESOLVED
from ...core.plugin import FrameworkPlugin, GraphBuilder, Project
from .sqlc import packages as sqlc_packages, parse_queries, query_files
from .syntax import (call_parts, child, enclosing_func_literal_call, join_path, normalize_path,
                     selector_chain, snake_plural, split_http_pattern, sql_tables, string_lit,
                     text, unwrap, url_path, walk)

GIN_VERBS = {"GET": "GET", "POST": "POST", "PUT": "PUT", "PATCH": "PATCH", "DELETE": "DELETE",
             "HEAD": "HEAD", "OPTIONS": "OPTIONS", "Any": "ANY", "Handle": None}
ECHO_VERBS = {"GET": "GET", "POST": "POST", "PUT": "PUT", "PATCH": "PATCH", "DELETE": "DELETE",
              "HEAD": "HEAD", "OPTIONS": "OPTIONS", "Any": "ANY"}
CHI_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE",
             "Head": "HEAD", "Options": "OPTIONS", "Connect": "CONNECT", "Trace": "TRACE",
             "Method": None, "MethodFunc": None}
HTTP_HANDLE = {"HandleFunc", "Handle"}
GORM_WRITE = {"Create", "Save", "Delete", "Updates", "Update", "CreateInBatches", "FirstOrCreate"}
GORM_READ = {"First", "Find", "Last", "Take", "Scan", "Pluck", "Count", "FirstOrInit"}
GORM_CHAIN = {"Model", "Table", "Where", "Select", "Joins", "Preload", "Omit", "Session", "WithContext"}
RESTY_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE",
               "Head": "HEAD", "Options": "OPTIONS"}
WRITE_SQL = {"exec", "execrows", "execresult", "batchexec", "copyfrom"}
SERVER_MODS = {
    "github.com/gin-gonic/gin": "gin",
    "github.com/labstack/echo": "echo",
    "github.com/labstack/echo/v4": "echo",
    "github.com/labstack/echo/v5": "echo",
    "github.com/go-chi/chi": "chi",
    "github.com/go-chi/chi/v5": "chi",
    "net/http": "net/http",
}


def _import_fw(path: str) -> str | None:
    if path in SERVER_MODS:
        return SERVER_MODS[path]
    if path.startswith("github.com/labstack/echo"):
        return "echo"
    if path.startswith("github.com/go-chi/chi"):
        return "chi"
    if path.startswith("github.com/gin-gonic/gin"):
        return "gin"
    return None


class GoWebPlugin(FrameworkPlugin):
    name, language = "goweb", "go"

    def detect(self, project: Project) -> bool:
        root = Path(project.root)
        if (root / "go.mod").is_file() or (root / "go.work").is_file():
            return True
        from ..go.plugin import GoPlugin
        return GoPlugin().detect(project)

    def contribute(self, project: Project, builder: GraphBuilder, lang_ctx) -> dict:
        if lang_ctx is None or not getattr(lang_ctx, "_gf", None):
            return {"status": "skipped", "reason": "go language plugin produced no files"}
        idx = GoWeb(project, builder, lang_ctx)
        return idx.run()


class GoWeb:
    def __init__(self, project: Project, builder: GraphBuilder, host):
        self.project = project
        self.root = Path(project.root)
        self.b = builder
        self.host = host
        self.st: dict = defaultdict(int)
        self.routers: dict[tuple[str, str], dict] = {}  # (file, name) -> {fw, prefix, mw}
        self.models: dict[str, str] = {}  # type fqn or short name -> table
        self.pending_http: list[dict] = []
        self.servers: dict[tuple[str, str], str] = {}  # (file, var) -> url prefix (httptest)

    def run(self) -> dict:
        self._gorm_models()
        self._sqlc()
        for gf in self.host._gf.values():
            self._file(gf)
        self._wire_fx()
        self._link_test_http()
        self._link_sqlc_calls()
        return dict(self.st)

    # ------------------------------------------------------------------ files
    def _file(self, gf) -> None:
        fw_imports = {_import_fw(p) for p in list(gf.imports.values()) + gf.dots}
        fw_imports.discard(None)
        self._collect_routers(gf)
        self._collect_mounts(gf)
        for d in self.host.bodies:
            if d.file != gf.rel:
                continue
            node = self.host._decl_node(gf, d)
            if node is None:
                continue
            body = next((c for c in node.children if c.type == "block"), None)
            if body is None:
                continue
            self._body(gf, d, body, fw_imports)
        if not gf.test:
            self._cobra_cron_file(gf)

    def _collect_routers(self, gf) -> None:
        for n in walk(gf.tree.root_node):
            if n.type not in ("short_var_declaration", "assignment_statement", "var_spec"):
                continue
            names, vals = self._assign(gf, n)
            for nm, val in zip(names, vals):
                info = self._router_value(gf, val)
                if info:
                    self.routers[(gf.rel, nm)] = info
                srv = self._server_value(gf, val)
                if srv:
                    self.servers[(gf.rel, nm)] = srv
        self._collect_strips(gf)

    def _assign(self, gf, n):
        names, vals = [], []
        if n.type == "var_spec":
            names = [text(gf, c) for c in n.children if c.type == "identifier"]
            expr = child(n, "expression_list")
            vals = [c for c in (expr.children if expr is not None else ()) if c.is_named]
            return names, vals
        lists = [c for c in n.children if c.type == "expression_list"]
        if len(lists) >= 2:
            names = [text(gf, c) for c in lists[0].children if c.type == "identifier"]
            vals = [c for c in lists[1].children if c.is_named]
        return names, vals

    def _router_value(self, gf, n) -> dict | None:
        if n is None:
            return None
        if n.type == "call_expression":
            recv, name, args = call_parts(gf, n)
            path = gf.imports.get(recv or "")
            fw = _import_fw(path or "")
            if name in ("NewRouter", "NewMux", "Default", "New") and fw:
                return {"fw": fw if fw != "net/http" else "chi" if name == "NewRouter" else fw,
                        "prefix": "", "mw": []}
            if name == "NewServeMux" or (recv in (None, "http") and name == "NewServeMux"):
                return {"fw": "net/http", "prefix": "", "mw": []}
            if name == "Default" and (fw == "gin" or recv == "gin"):
                return {"fw": "gin", "prefix": "", "mw": []}
            if name == "New" and (fw == "echo" or recv == "echo"):
                return {"fw": "echo", "prefix": "", "mw": []}
            if name == "Group" and args:
                parent = self.routers.get((gf.rel, recv or ""), {"fw": fw or "gin", "prefix": "", "mw": []})
                pref = string_lit(gf, args[0]) or ""
                mw = [self._mw_name(gf, a) for a in args[1:]]
                return {"fw": parent.get("fw") or fw or "gin",
                        "prefix": join_path(parent.get("prefix") or "", pref) if pref else parent.get("prefix") or "",
                        "mw": list(parent.get("mw") or []) + [m for m in mw if m]}
            if name == "With" and args:
                parent = self.routers.get((gf.rel, recv or ""), {"fw": "chi", "prefix": "", "mw": []})
                mw = [self._mw_name(gf, a) for a in args]
                return {"fw": parent.get("fw") or "chi", "prefix": parent.get("prefix") or "",
                        "mw": list(parent.get("mw") or []) + [m for m in mw if m]}
            if name == "NewRouter" and (recv in (None, "chi") or fw == "chi"):
                return {"fw": "chi", "prefix": "", "mw": []}
        if n.type == "identifier":
            return self.routers.get((gf.rel, text(gf, n)))
        return None

    def _collect_mounts(self, gf) -> None:
        """Chi `Mount` prefixes, collected before routes so `sub.Get` sees the mount path."""
        for n in walk(gf.tree.root_node):
            if n.type != "call_expression":
                continue
            recv, name, args = call_parts(gf, n)
            if name != "Mount" or len(args) < 2:
                continue
            pref = string_lit(gf, args[0]) or ""
            child_n = args[1]
            child_name = text(gf, child_n) if child_n.type == "identifier" else None
            if not child_name:
                continue
            parent = self.routers.get((gf.rel, recv or ""), {"fw": "chi", "prefix": "", "mw": []})
            info = self.routers.setdefault((gf.rel, child_name), {"fw": parent.get("fw") or "chi",
                                                                  "prefix": "", "mw": []})
            info["prefix"] = join_path(parent.get("prefix") or "", pref)
            info["mw"] = list(parent.get("mw") or []) + list(info.get("mw") or [])
            self.st["mounts"] += 1

    def _collect_strips(self, gf) -> None:
        """`http.Handle("/api/", http.StripPrefix("/api", mux))` prefixes routes on `mux`."""
        for n in walk(gf.tree.root_node):
            if n.type != "call_expression":
                continue
            recv, name, args = call_parts(gf, n)
            handler = None
            mount = None
            if name in HTTP_HANDLE and args:
                mount = string_lit(gf, args[0])
                handler = args[1] if len(args) > 1 else None
            if handler is None or handler.type != "call_expression":
                continue
            hrecv, hname, hargs = call_parts(gf, handler)
            if hname != "StripPrefix" or len(hargs) < 2:
                continue
            pref = string_lit(gf, hargs[0]) or ""
            inner = hargs[1]
            child_name = text(gf, inner) if inner.type == "identifier" else None
            if not child_name:
                continue
            _, path = split_http_pattern(mount or pref)
            info = self.routers.setdefault((gf.rel, child_name), {"fw": "net/http", "prefix": "", "mw": []})
            info["prefix"] = join_path(info.get("prefix") or "", pref or path)
            info["fw"] = info.get("fw") or "net/http"
            self.st["mounts"] += 1

    def _server_value(self, gf, n) -> str | None:
        if n is None or n.type != "call_expression":
            return None
        recv, name, _ = call_parts(gf, n)
        path = gf.imports.get(recv or "")
        if name == "NewServer" and (recv == "httptest" or (path or "").endswith("httptest")):
            return ""
        return None

    def _body(self, gf, decl, body, fw_imports) -> None:
        for n in walk(body):
            if n.type != "call_expression":
                continue
            recv, name, args = call_parts(gf, n)
            line = n.start_point[0] + 1
            if not gf.test:
                self._route_call(gf, decl, n, recv, name, args, line, fw_imports)
                self._use_call(gf, recv, name, args)
                self._mount_call(gf, decl, n, recv, name, args, line)
                self._gorm_call(gf, decl, n, recv, name, args, line)
                self._http_client(gf, decl, n, recv, name, args, line, test=False)
                self._cobra_cron(gf, decl, n, recv, name, args, line)
            else:
                self._test_http(gf, decl, n, recv, name, args, line)
                self._http_client(gf, decl, n, recv, name, args, line, test=True)
                self._subtest(gf, decl, n, recv, name, args, line)

    # ------------------------------------------------------------------ routes
    def _route_call(self, gf, decl, n, recv, name, args, line, fw_imports) -> None:
        chain_mw = []
        recv_name = recv
        # r.With(mw).Post(...)
        fn = n.children[0] if n.children else None
        if fn is not None and fn.type == "selector_expression":
            op = fn.children[0] if fn.children else None
            if op is not None and op.type == "call_expression":
                inner_recv, wname, wargs = call_parts(gf, op)
                while wname == "With":
                    chain_mw = [self._mw_name(gf, a) for a in wargs] + chain_mw
                    recv_name = inner_recv
                    op_fn = op.children[0] if op.children else None
                    if op_fn is None or op_fn.type != "selector_expression":
                        break
                    op = op_fn.children[0] if op_fn.children else None
                    if op is None or op.type != "call_expression":
                        break
                    inner_recv, wname, wargs = call_parts(gf, op)
                if recv_name is None:
                    recv_name = inner_recv
        if not name or not args:
            return
        fw = self._fw_of(gf, recv_name, fw_imports)
        method = None
        path = None
        handler_n = None
        mw = list(chain_mw)
        if name in HTTP_HANDLE and fw in (None, "net/http", "chi") and (
                recv_name in (None, "http") or fw == "net/http" or self._is_mux(gf, recv_name)):
            path = string_lit(gf, args[0])
            if path is None:
                return
            method, path = split_http_pattern(path)
            method = method or "ANY"
            handler_n = args[1] if len(args) > 1 else None
            if handler_n is not None and handler_n.type == "call_expression":
                _, hname, _ = call_parts(gf, handler_n)
                if hname == "StripPrefix":
                    return
            if handler_n is not None and handler_n.type == "identifier":
                if (gf.rel, text(gf, handler_n)) in self.routers:
                    return
            fw = "net/http"
        elif fw == "chi" or (name in CHI_VERBS and fw != "gin" and fw != "echo"):
            if name not in CHI_VERBS:
                return
            if name in ("Method", "MethodFunc") and len(args) >= 2:
                method = (string_lit(gf, args[0]) or "ANY").upper()
                path = string_lit(gf, args[1])
                handler_n = args[-1]
            else:
                method = CHI_VERBS[name]
                path = string_lit(gf, args[0])
                handler_n = args[-1] if len(args) > 1 else None
            fw = fw or "chi"
        elif name in GIN_VERBS and (fw in ("gin", "echo") or name.isupper() or name in ("Any", "Handle")):
            if name == "Handle" and len(args) >= 2:
                method = (string_lit(gf, args[0]) or "ANY").upper()
                path = string_lit(gf, args[1])
                rest = args[2:]
            else:
                method = GIN_VERBS.get(name) or ECHO_VERBS.get(name)
                path = string_lit(gf, args[0])
                rest = args[1:]
            if path is None or method is None:
                return
            handler_n = rest[-1] if rest else None
            mw += [self._mw_name(gf, a) for a in rest[:-1]]
            fw = fw or ("echo" if "echo" in fw_imports else "gin")
        else:
            return
        if path is None:
            return
        prefix, mount_mw = self._prefix_mw(gf, n, recv_name)
        uri = join_path(prefix, path)
        handler = self._handler_id(gf, decl, handler_n)
        guards = [g for g in (mount_mw + mw) if g]
        self._emit_route(method, uri, handler, gf.rel, line, fw, guards)

    def _fw_of(self, gf, recv, fw_imports) -> str | None:
        info = self.routers.get((gf.rel, recv or ""))
        if info:
            return info.get("fw")
        if recv in (None, "http"):
            return "net/http" if "net/http" in fw_imports or recv == "http" else None
        if recv in gf.imports:
            return _import_fw(gf.imports[recv])
        if len(fw_imports) == 1:
            return next(iter(fw_imports))
        if "chi" in fw_imports:
            return "chi"
        if "gin" in fw_imports:
            return "gin"
        if "echo" in fw_imports:
            return "echo"
        if "net/http" in fw_imports:
            return "net/http"
        return None

    def _is_mux(self, gf, recv) -> bool:
        info = self.routers.get((gf.rel, recv or ""))
        return bool(info and info.get("fw") == "net/http")

    def _prefix_mw(self, gf, call, recv) -> tuple[str, list[str]]:
        prefix, mw = "", []
        info = self.routers.get((gf.rel, recv or ""))
        if info:
            prefix = info.get("prefix") or ""
            mw.extend(info.get("mw") or [])
        # enclosing Route / Group / Mount callbacks, innermost last
        mounts = []
        cur = call
        while True:
            host = enclosing_func_literal_call(cur)
            if host is None:
                break
            _, hname, hargs = call_parts(gf, host)
            # chained With: skip
            if hname in ("Route", "Group", "Mount") and hargs:
                pref = string_lit(gf, hargs[0]) or ""
                extra = []
                if hname == "Group":
                    extra = [self._mw_name(gf, a) for a in hargs[1:] if a.type != "func_literal"]
                mounts.append((pref, extra, hname))
            cur = host
        for pref, extra, _hname in reversed(mounts):
            if pref:
                prefix = join_path(prefix, pref)
            mw.extend(g for g in extra if g)
        # Use() on this receiver or an enclosing router, earlier in the file
        mw.extend(self._uses_for(gf, recv, call.start_point[0] + 1))
        return prefix, mw

    def _uses_for(self, gf, recv, line) -> list[str]:
        out = []
        names = {recv} if recv else set()
        # enclosing Route / Group callback routers share Use() on the parent in source order
        cur = None
        for n in walk(gf.tree.root_node):
            if n.type == "call_expression" and n.start_point[0] + 1 == line:
                cur = n
                break
        hop = cur
        while hop is not None:
            host = enclosing_func_literal_call(hop)
            if host is None:
                break
            r, hname, _ = call_parts(gf, host)
            if r:
                names.add(r)
            hop = host
        for n in walk(gf.tree.root_node):
            if n.type != "call_expression" or n.start_point[0] + 1 > line:
                continue
            r, name, args = call_parts(gf, n)
            if name != "Use":
                continue
            if r in names:
                out.extend(self._mw_name(gf, a) for a in args)
        return [x for x in out if x]

    def _use_call(self, gf, recv, name, args) -> None:
        if name != "Use" or not recv:
            return
        info = self.routers.setdefault((gf.rel, recv), {"fw": None, "prefix": "", "mw": []})
        for a in args:
            mw = self._mw_name(gf, a)
            if mw and mw not in info["mw"]:
                info["mw"].append(mw)

    def _mount_call(self, gf, decl, n, recv, name, args, line) -> None:
        if name == "StripPrefix" or (recv in (None, "http") and name == "StripPrefix"):
            return
        return

    def _mw_name(self, gf, n) -> str | None:
        if n is None:
            return None
        if n.type == "identifier":
            return text(gf, n)
        if n.type == "selector_expression":
            return text(gf, n).rsplit(".", 1)[-1]
        if n.type == "call_expression":
            recv, name, _ = call_parts(gf, n)
            return name or (recv.rsplit(".", 1)[-1] if recv else None)
        if n.type == "func_literal":
            return None
        return text(gf, n).split("(")[0].rsplit(".", 1)[-1] or None

    def _handler_id(self, gf, decl, n) -> str | None:
        n = unwrap(n)
        if n is None:
            return None
        if n.type == "call_expression":
            recv, name, args = call_parts(gf, n)
            if name == "HandlerFunc" and args:
                return self._handler_id(gf, decl, args[0])
            if name:
                return self._lookup(gf, recv, name)
        if n.type == "identifier":
            return self._lookup(gf, None, text(gf, n))
        if n.type == "selector_expression":
            self.host.cur = gf
            recv, name = self.host._sel(n)
            return self._lookup(gf, recv, name)
        if n.type == "func_literal":
            return None
        return None

    def _lookup(self, gf, recv, name) -> str | None:
        if not name:
            return None
        if recv is None:
            fn = self.host.funcs.get(gf.pkg_path, {}).get(name)
            if fn:
                return fn.id
            for path in gf.dots:
                fn = self.host.funcs.get(path, {}).get(name)
                if fn:
                    return fn.id
            hits = [d for d in self.host.by_name.get(name, []) if d.kind == "function"]
            return hits[0].id if len(hits) == 1 else None
        path = gf.imports.get(recv)
        if path:
            fn = self.host.funcs.get(path, {}).get(name)
            if fn:
                return fn.id
        # method value h.GetBook
        ty = None
        # locals of any body in this file
        for owner, env in gf.locals.items():
            if recv in env:
                ty = env[recv]
                break
        if ty is None:
            # field of a struct constructed as h := &Handlers{}
            ty = recv[:1].upper() + recv[1:] if recv else None
        if ty:
            q = self.host._qualify(ty, gf) if hasattr(self.host, "_qualify") else ty
            ms = self.host.methods.get(q, {}).get(name) or self.host.methods.get(f"{gf.pkg_path}.{ty}", {}).get(name)
            if ms:
                return ms[0].id
            hits = [d for d in self.host.by_name.get(name, []) if d.kind == "method" and d.recv == ty.split(".")[-1]]
            if len(hits) == 1:
                return hits[0].id
        hits = [d for d in self.host.by_name.get(name, []) if d.kind in ("function", "method")]
        return hits[0].id if len(hits) == 1 else None

    def _emit_route(self, method, uri, handler, file, line, fw, guards) -> str:
        uri = normalize_path(uri) if not uri.startswith("/") else uri
        if uri != "/" and uri.endswith("/"):
            uri = uri.rstrip("/")
        key = f"{method} {uri}"
        attrs = {"uri": uri, "method": method, "framework": fw}
        if guards:
            attrs["middleware"] = list(dict.fromkeys(guards))
        rid = self.b.add_node("route", key, name=key, file=file, line=line, lang="go",
                              entry_kind="http_route", attrs=attrs)
        node = self.b.nodes[rid]
        if node.entry_kind is None:
            node.entry_kind = "http_route"
        if guards:
            prev = list(node.attrs.get("middleware") or [])
            node.attrs["middleware"] = list(dict.fromkeys(prev + guards))
        if handler:
            self.b.add_edge(rid, handler, "ROUTES_TO", file, line, HEURISTIC)
            hn = self.b.nodes.get(handler)
            node.attrs.setdefault("handler", hn.name if hn is not None else handler)
            for g in guards:
                gid = self._lookup_mw(g)
                if gid:
                    self.b.add_edge(rid, gid, "USES_MIDDLEWARE", file, line, HEURISTIC, name=g)
        self.st["routes"] += 1
        return rid

    def _lookup_mw(self, name: str) -> str | None:
        hits = [d for d in self.host.by_name.get(name, []) if d.kind in ("function", "method")]
        return hits[0].id if len(hits) == 1 else None

    # ------------------------------------------------------------------ GORM
    def _gorm_models(self) -> None:
        table_of_method = {}
        for d in self.host.decls.values():
            if d.kind == "method" and d.name == "TableName":
                lit = self._return_string(d)
                if lit:
                    table_of_method[f"{d.pkg}.{d.recv}"] = lit
        for d in self.host.types.values():
            if d.go_kind != "struct" or d.name in ("DB", "Queries"):
                continue
            gf = self.host._gf.get(d.file)
            if gf is None or gf.test:
                continue
            # GORM model: has a TableName method, a gorm tag, or the file imports gorm
            src = gf.src.decode("utf-8", "replace")
            imports_gorm = any("gorm.io" in p or p.endswith("/gorm") for p in gf.imports.values())
            tagged = "gorm:" in src
            table = table_of_method.get(d.fqn)
            if table is None and not imports_gorm and not tagged:
                continue
            if table is None:
                table = snake_plural(d.name)
            self.models[d.fqn] = table
            self.models[d.name] = table
            tid = self.b.add_node("table", table, name=table, lang="go")
            self.b.add_edge(d.id, tid, "MAPS_TO_TABLE", d.file, d.line, HEURISTIC)
            self.st["gorm_models"] += 1

    def _return_string(self, d) -> str | None:
        gf = self.host._gf.get(d.file)
        if gf is None:
            return None
        node = self.host._decl_node(gf, d)
        if node is None:
            return None
        for n in walk(node):
            if n.type in ("interpreted_string_literal", "raw_string_literal"):
                return string_lit(gf, n)
        return None

    def _gorm_call(self, gf, decl, n, recv, name, args, line) -> None:
        if name not in GORM_WRITE | GORM_READ | GORM_CHAIN | {"Table", "Model"}:
            # still inspect chains whose last call is a GORM op
            chain = selector_chain(gf, n)
            names = [c[1] for c in chain]
            if not any(x in GORM_WRITE | GORM_READ for x in names):
                return
        chain = selector_chain(gf, n)
        if not chain:
            chain = [(recv, name, args)]
        table = None
        model = None
        op = None
        for _r, nm, ag in chain:
            if nm == "Table" and ag:
                table = string_lit(gf, ag[0]) or table
            elif nm == "Model" and ag:
                model = self._model_name(gf, decl, ag[0]) or model
            elif nm in GORM_WRITE | GORM_READ:
                op = nm
                if ag and model is None:
                    model = self._model_name(gf, decl, ag[0]) or model
        if op is None:
            return
        if table is None and model:
            table = self.models.get(model) or self.models.get(model.split(".")[-1])
            if table is None:
                table = snake_plural(model.split(".")[-1])
        if not table:
            return
        tid = self.b.add_node("table", table, name=table, lang="go")
        kind = "WRITES_TABLE" if op in GORM_WRITE else "READS_TABLE"
        self.b.add_edge(decl.id, tid, kind, gf.rel, line, HEURISTIC, via="gorm", op=op)
        self.st["gorm_ops"] += 1

    def _model_name(self, gf, decl, n) -> str | None:
        if n is None:
            return None
        if n.type == "unary_expression":
            inner = next((c for c in n.children if c.is_named), None)
            return self._model_name(gf, decl, inner)
        if n.type == "composite_literal":
            ty = next((c for c in n.children if c.type in ("type_identifier", "qualified_type")), None)
            return text(gf, ty) if ty is not None else None
        if n.type == "identifier":
            env = gf.locals.get(decl.id, {})
            return env.get(text(gf, n))
        if n.type == "slice_type":
            return None
        # &[]Book{} 
        if n.type == "unary_expression":
            return self._model_name(gf, decl, n.children[-1] if n.children else None)
        inner = next((c for c in walk(n) if c.type in ("type_identifier", "qualified_type")), None)
        return text(gf, inner) if inner is not None else None

    # ------------------------------------------------------------------ sqlc
    def _sqlc(self) -> None:
        self.sqlc_methods: dict[str, str] = {}
        for spec in sqlc_packages(self.root):
            out = spec.get("out") or "."
            pkg_path = self._pkg_of_dir(out)
            self.b.add_node("class", f"{pkg_path}.Queries", name="Queries", fqn=f"{pkg_path}.Queries",
                            lang="go", module=pkg_path, attrs={"go_kind": "struct", "sqlc": True})
            for qf in query_files(self.root, spec):
                rel = str(qf.relative_to(self.root)).replace("\\", "/")
                for q in parse_queries(qf):
                    reads, writes = sql_tables(q["sql"])
                    if q["cmd"] in WRITE_SQL and not writes:
                        writes = reads
                        reads = set()
                    fid = f"method:{pkg_path}.Queries.{q['name']}"
                    self.b.add_node("method", f"{pkg_path}.Queries.{q['name']}", name=q["name"],
                                    fqn=f"{pkg_path}.Queries.{q['name']}", file=rel, line=q["line"],
                                    lang="go", module=pkg_path, attrs={"sqlc": True, "cmd": q["cmd"]})
                    self.sqlc_methods[q["name"]] = fid
                    for t in reads:
                        self.b.add_node("table", t, name=t, lang="go")
                        self.b.add_edge(fid, f"table:{t}", "READS_TABLE", rel, q["line"], EXACT, via="sqlc")
                    for t in writes:
                        self.b.add_node("table", t, name=t, lang="go")
                        self.b.add_edge(fid, f"table:{t}", "WRITES_TABLE", rel, q["line"], EXACT, via="sqlc")
                    self.st["sqlc_queries"] += 1

    def _pkg_of_dir(self, out: str) -> str:
        from ..go.modules import package_of
        rel = out.strip("./") or "."
        fake = "x.go" if rel in (".", "") else f"{rel.rstrip('/')}/x.go"
        return package_of(fake, self.host.modules)

    def _link_sqlc_calls(self) -> None:
        methods = getattr(self, "sqlc_methods", {})
        if not methods:
            return
        for owner, name, recv, line, gf, decl in self.host.calls:
            fid = methods.get(name)
            if not fid:
                continue
            self.b.add_edge(owner, fid, "CALLS", gf.rel, line, HEURISTIC, via="sqlc")

    # ------------------------------------------------------------------ cobra / cron
    def _cobra_cron_file(self, gf) -> None:
        pass

    def _cobra_cron(self, gf, decl, n, recv, name, args, line) -> None:
        if name == "AddFunc" and len(args) >= 2:
            job = self._handler_id(gf, decl, args[1])
            spec = string_lit(gf, args[0]) or "cron"
            sid = self.b.add_node("schedule", spec, name=spec, file=gf.rel, line=line, lang="go",
                                  entry_kind="scheduled", attrs={"framework": "cron"})
            if job:
                self.b.add_edge(sid, job, "SCHEDULES", gf.rel, line, HEURISTIC)
                jn = self.b.nodes.get(job)
                if jn is not None and jn.entry_kind is None:
                    jn.entry_kind = "scheduled"
            self.st["cron"] += 1
        # cobra.Command composite may not be a call; handled below
        self._cobra_composites(gf, decl)

    def _cobra_composites(self, gf, decl) -> None:
        node = self.host._decl_node(gf, decl)
        if node is None:
            return
        seen = getattr(self, "_cobra_seen", None)
        if seen is None:
            self._cobra_seen = seen = set()
        for n in walk(node):
            if n.type != "composite_literal":
                continue
            ty = next((c for c in n.children if c.type in ("type_identifier", "qualified_type")), None)
            tname = text(gf, ty) if ty is not None else ""
            if not tname.endswith("Command"):
                continue
            key = (gf.rel, n.start_byte)
            if key in seen:
                continue
            seen.add(key)
            use = None
            handler = None
            body = child(n, "literal_value")
            for el in (body.children if body is not None else ()):
                if el.type not in ("keyed_element", "literal_element"):
                    continue
                kids = [c for c in el.children if c.is_named]
                if len(kids) < 2:
                    continue
                k, v = text(gf, unwrap(kids[0])), unwrap(kids[1])
                if k == "Use":
                    use = string_lit(gf, v)
                elif k in ("Run", "RunE"):
                    handler = self._handler_id(gf, decl, v)
            if not use:
                continue
            cname = use.split()[0]
            cid = self.b.add_node("command", cname, name=cname, file=gf.rel, line=n.start_point[0] + 1,
                                  lang="go", entry_kind="cli_command", attrs={"framework": "cobra", "use": use})
            if handler:
                self.b.add_edge(cid, handler, "HANDLED_BY", gf.rel, n.start_point[0] + 1, HEURISTIC)
            self.st["commands"] += 1

    # ------------------------------------------------------------------ HTTP clients
    def _http_client(self, gf, decl, n, recv, name, args, line, test: bool) -> None:
        method = path = None
        client = None
        path_imp = gf.imports.get(recv or "")
        if name in ("Get", "Post", "Head") and (recv in (None, "http") or path_imp == "net/http"):
            method = name.upper()
            path = string_lit(gf, args[0]) if args else None
            client = "net/http"
        elif name in ("NewRequest", "NewRequestWithContext") and (
                recv in (None, "http") or path_imp == "net/http"):
            idx = 1 if name == "NewRequestWithContext" else 0
            if len(args) > idx + 1:
                method = (string_lit(gf, args[idx]) or "GET").upper()
                path = string_lit(gf, args[idx + 1])
            client = "net/http"
        elif name in RESTY_VERBS:
            # resty: c.R().Get(url) or client.Get(url) when resty is imported
            resty = any("resty" in p for p in gf.imports.values())
            chain = selector_chain(gf, n)
            if resty or any(c[1] == "R" for c in chain):
                method = RESTY_VERBS[name]
                path = string_lit(gf, args[0]) if args else None
                client = "resty"
        if not method or not path or not client:
            return
        pth = url_path(path) or path
        if test:
            self.pending_http.append({"src": decl.id, "method": method, "path": pth, "file": gf.rel,
                                      "line": line, "via": client})
            return
        origin = None
        raw = path
        if "://" in raw:
            origin = raw.split("://", 1)[0] + "://" + raw.split("://", 1)[1].split("/", 1)[0]
        key = f"{method} {pth}" if origin is None else f"{method} {origin}{pth}"
        nid = self.b.add_node("http", key, key, fqn=key, lang="go",
                              attrs={"method": method, "path": pth, "client": client, "origin": origin,
                                     "origin_kind": "api" if origin is None else "other"})
        self.b.add_edge(decl.id, nid, "HTTP_CALLS", gf.rel, line, HEURISTIC, client=client, url=raw)
        self.st["http_clients"] += 1

    def _test_http(self, gf, decl, n, recv, name, args, line) -> None:
        path_imp = gf.imports.get(recv or "")
        if name in ("NewRequest", "NewRequestWithContext") and (
                recv in (None, "httptest") or (path_imp or "").endswith("httptest")):
            idx = 1 if name == "NewRequestWithContext" else 0
            if len(args) > idx + 1:
                method = (string_lit(gf, args[idx]) or "GET").upper()
                raw = string_lit(gf, args[idx + 1]) or ""
                pth = url_path(raw)
                if pth:
                    self.pending_http.append({"src": decl.id, "method": method, "path": pth,
                                              "file": gf.rel, "line": line, "via": "httptest"})
                    self.st["httptest"] += 1

    def _subtest(self, gf, decl, n, recv, name, args, line) -> None:
        if name != "Run" or len(args) < 1:
            return
        title = string_lit(gf, args[0])
        if not title:
            return
        if decl.entry_kind if hasattr(decl, "entry_kind") else False:
            pass
        parent = self.b.nodes.get(decl.id)
        if parent is None or parent.entry_kind != "test":
            return
        key = f"{decl.fqn}/{title}"
        tid = self.b.add_node("test", key, name=f"{decl.name}/{title}", fqn=key, file=gf.rel, line=line,
                              lang="go", module=decl.pkg, entry_kind="test",
                              attrs={"framework": "go test", "test": True, "subtest": title})
        self.b.add_edge(tid, decl.id, "TEST_CALLS", gf.rel, line, EXACT, via="t.Run")
        self.st["subtests"] += 1

    def _link_test_http(self) -> None:
        if not self.pending_http:
            return
        from ...link import match_endpoint
        routes = []
        for nid, n in self.b.nodes.items():
            a = n.attrs or {}
            if n.kind != "route" or not a.get("uri") or not a.get("method") or a.get("method") == "WS":
                continue
            routes.append({"id": nid, "uri": a["uri"], "method": a["method"],
                           "uris": [("as-declared", a["uri"])], "file": n.file, "line": n.line or 0})
        for rec in self.pending_http:
            path = rec["path"]
            if not path.startswith("/"):
                continue
            method = rec["method"] if rec["method"] != "ANY" else "GET"
            res = match_endpoint(method, path, routes, "api") if routes else {"matched": []}
            if not res.get("matched") and rec["method"] == "ANY":
                res = match_endpoint("GET", path, routes, "api") if routes else {"matched": []}
            for mm in res.get("matched") or []:
                self.b.add_edge(rec["src"], mm["route"], "TEST_HTTP", rec["file"], rec["line"],
                                mm["confidence"], via=rec["via"], path=path)
                self.st["test_http"] += 1

    # ------------------------------------------------------------------ Wire / fx
    def _wire_fx(self) -> None:
        providers: list[str] = []
        for gf in self.host._gf.values():
            if gf.test:
                continue
            for n in walk(gf.tree.root_node):
                if n.type != "call_expression":
                    continue
                recv, name, args = call_parts(gf, n)
                path = gf.imports.get(recv or "")
                if name == "Build" and (recv == "wire" or (path or "").endswith("/wire") or path == "github.com/google/wire"):
                    providers += [self._prov_name(gf, a) for a in args]
                elif name == "Provide" and (recv == "fx" or (path or "").endswith("/fx") or "uber.org/fx" in (path or "")):
                    providers += [self._prov_name(gf, a) for a in args]
                elif name == "Bind" and (recv == "wire" or (path or "").endswith("/wire")):
                    self._wire_bind(gf, args, n.start_point[0] + 1)
        providers = [p for p in providers if p]
        concretes = []
        for pname in providers:
            fn = self._find_func(pname)
            if fn is None:
                continue
            ret = (fn.ret or "").lstrip("*")
            if ret:
                concretes.append((fn, ret))
        ifaces = [d for d in self.host.types.values() if d.go_kind == "interface"]
        for fn, ret in concretes:
            ret_short = ret.split(".")[-1]
            conc = next((t for t in self.host.types.values() if t.name == ret_short), None)
            if conc is None:
                continue
            for iface in ifaces:
                need = set(self.host.methods.get(iface.fqn, {}))
                have = self.host._method_set(conc.fqn) if hasattr(self.host, "_method_set") else set()
                if need and need <= have:
                    self.b.add_edge(iface.id, conc.id, "BOUND_TO", fn.file, fn.line, HEURISTIC, via="wire-fx")
                    self.st["bound_to"] += 1
        # interface parameter of a provider bound to a concrete provider return
        for pname in providers:
            fn = self._find_func(pname)
            if fn is None:
                continue
            for _arg, ty in (fn.types or {}).items():
                short = ty.lstrip("*").split(".")[-1]
                iface = next((t for t in ifaces if t.name == short), None)
                if iface is None:
                    continue
                for other, ret in concretes:
                    if other.id == fn.id:
                        continue
                    conc = next((t for t in self.host.types.values() if t.name == ret.split(".")[-1]), None)
                    if conc is None:
                        continue
                    need = set(self.host.methods.get(iface.fqn, {}))
                    have = self.host._method_set(conc.fqn) if hasattr(self.host, "_method_set") else set()
                    if need and need <= have:
                        self.b.add_edge(iface.id, conc.id, "BOUND_TO", fn.file, fn.line, HEURISTIC, via="wire-fx")
                        self.st["bound_to"] += 1

    def _prov_name(self, gf, n) -> str | None:
        if n.type == "identifier":
            return text(gf, n)
        if n.type == "selector_expression":
            return text(gf, n).rsplit(".", 1)[-1]
        return None

    def _find_func(self, name: str):
        hits = [d for d in self.host.by_name.get(name, []) if d.kind == "function"]
        return hits[0] if len(hits) == 1 else (hits[0] if hits else None)

    def _wire_bind(self, gf, args, line) -> None:
        names = []
        for a in args:
            inner = None
            if a.type == "call_expression":
                _, nm, cargs = call_parts(gf, a)
                if nm == "new" and cargs:
                    inner = cargs[0]
            target = inner or a
            if target.type == "unary_expression":
                target = next((c for c in target.children if c.is_named), target)
            if target.type == "composite_literal":
                ty = next((c for c in target.children if c.type in ("type_identifier", "qualified_type")), None)
                if ty is not None:
                    names.append(text(gf, ty).split(".")[-1])
            elif target.type in ("type_identifier", "identifier"):
                names.append(text(gf, target).split(".")[-1])
        if len(names) >= 2:
            iface = next((t for t in self.host.types.values() if t.name == names[0]), None)
            conc = next((t for t in self.host.types.values() if t.name == names[1]), None)
            if iface and conc:
                self.b.add_edge(iface.id, conc.id, "BOUND_TO", gf.rel, line, HEURISTIC, via="wire.Bind")
                self.st["bound_to"] += 1
