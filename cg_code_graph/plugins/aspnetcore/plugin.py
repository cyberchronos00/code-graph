"""ASP.NET Core facts on the C# syntax trees.

Routes: controllers (`[ApiController]`, `[Route]`, `[HttpGet]` / `[HttpPost]` / …, `[controller]` /
`[action]` tokens, `{id:int}` → `{id}`) and minimal APIs (`MapGet` / `MapPost` / …, nested
`MapGroup`). Guards: `[Authorize]` / `[AllowAnonymous]`, `.RequireAuthorization(...)`, endpoint
filters by name. A global fallback policy is noted, not copied onto each route.
DI: `AddScoped` / `AddTransient` / `AddSingleton` → `BOUND_TO`; constructor injection → `INJECTS`;
`AddHttpClient<T>()`. EF Core `DbSet` tables, LINQ reads / writes. `BackgroundService` /
`IHostedService` entry points. `HttpClient` and Refit clients for `cg link`. xUnit / NUnit / MSTest
and `WebApplicationFactory` `TEST_HTTP`.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from ...core.model import EXACT, HEURISTIC, RESOLVED
from ...core.plugin import FrameworkPlugin, GraphBuilder, Project
from ..csharp.plugin import walk

HTTP_ATTR = {"HttpGet": "GET", "HttpPost": "POST", "HttpPut": "PUT", "HttpPatch": "PATCH",
             "HttpDelete": "DELETE", "HttpHead": "HEAD", "HttpOptions": "OPTIONS"}
MAP_VERBS = {"MapGet": "GET", "MapPost": "POST", "MapPut": "PUT", "MapPatch": "PATCH",
             "MapDelete": "DELETE", "MapMethods": None}
DI_ADD = {"AddScoped", "AddTransient", "AddSingleton"}
HTTP_CLIENT = {
    "GetAsync": "GET", "GetStringAsync": "GET", "GetByteArrayAsync": "GET", "GetStreamAsync": "GET",
    "GetFromJsonAsync": "GET", "PostAsync": "POST", "PostAsJsonAsync": "POST",
    "PutAsync": "PUT", "PutAsJsonAsync": "PUT", "PatchAsync": "PATCH", "PatchAsJsonAsync": "PATCH",
    "DeleteAsync": "DELETE", "SendAsync": None,
}
REFIT = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE",
         "Head": "HEAD"}
TEST_ATTR = {"Fact": "xunit", "Theory": "xunit", "Test": "nunit", "TestCase": "nunit",
             "TestMethod": "mstest"}
LINQ_READ = {"Where", "Find", "FindAsync", "First", "FirstAsync", "FirstOrDefault", "FirstOrDefaultAsync",
             "Single", "SingleAsync", "SingleOrDefault", "SingleOrDefaultAsync", "Any", "AnyAsync",
             "Count", "CountAsync", "ToList", "ToListAsync", "ToArray", "ToArrayAsync", "Select",
             "Include", "ThenInclude", "OrderBy", "Skip", "Take", "AsNoTracking"}
LINQ_WRITE = {"Add", "AddAsync", "AddRange", "AddRangeAsync", "Update", "UpdateRange", "Remove",
              "RemoveRange", "Attach"}
CONSTRAINT = re.compile(r"\{(\*{0,2}\w+)(?::[^{}]+)?(\?)?\}")
FALLBACK = re.compile(r"FallbackPolicy|RequireAuthenticatedUser\s*\(")


def normalize_route(path: str) -> str:
    path = CONSTRAINT.sub(lambda m: "{" + m.group(1).lstrip("*") + "}", path or "")
    if not path.startswith("/"):
        path = "/" + path
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return path or "/"


def join_path(prefix: str, path: str) -> str:
    if not path or path == "/":
        return normalize_route(prefix or "/")
    if not prefix or prefix == "/":
        return normalize_route(path)
    return normalize_route(prefix.rstrip("/") + "/" + path.lstrip("/"))


def string_lit(cf, n) -> str | None:
    if n is None:
        return None
    if n.type == "string_literal":
        inner = next((c for c in n.children if c.type in ("string_literal_content", "string_content")), None)
        return cf.src[inner.start_byte:inner.end_byte].decode("utf-8", "replace") if inner is not None else ""
    if n.type in ("interpolated_string_expression", "interpolated_verbatim_string_expression"):
        parts = []
        for c in n.children:
            if c.type in ("string_content", "interpolated_string_text"):
                parts.append(text(cf, c))
            elif c.type == "interpolation":
                expr = next((x for x in c.children if x.is_named and x.type != "interpolation_brace"), None)
                name = (text(cf, expr) if expr is not None else "x").split(".")[-1]
                parts.append("{" + name + "}")
        return "".join(parts)
    if n.type == "argument":
        inner = next((c for c in n.children if c.is_named), None)
        return string_lit(cf, inner)
    return None


def text(cf, n) -> str:
    return cf.src[n.start_byte:n.end_byte].decode("utf-8", "replace")


class AspNetCorePlugin(FrameworkPlugin):
    name, language = "aspnetcore", "csharp"

    def detect(self, project: Project) -> bool:
        root = Path(project.root)
        if _aspnet_project(root):
            return True
        from ..csharp.plugin import CsharpPlugin
        return CsharpPlugin().detect(project) and _aspnet_source(root)

    def contribute(self, project: Project, builder: GraphBuilder, lang_ctx) -> dict:
        if lang_ctx is None or not getattr(lang_ctx, "_cf", None):
            return {"status": "skipped", "reason": "csharp language plugin produced no files"}
        idx = AspNet(project, builder, lang_ctx)
        return idx.run()


def _aspnet_project(root: Path) -> bool:
    for p in list(root.glob("*.csproj")) + list(root.glob("*/*.csproj")):
        try:
            t = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "Microsoft.NET.Sdk.Web" in t or "Microsoft.AspNetCore" in t:
            return True
    return False


def _aspnet_source(root: Path) -> bool:
    n = 0
    for p in root.rglob("*.cs"):
        if any(part in ("bin", "obj") for part in p.parts):
            continue
        n += 1
        if n > 200:
            break
        try:
            t = p.read_text(encoding="utf-8", errors="replace")[:8000]
        except OSError:
            continue
        if "Microsoft.AspNetCore" in t or "MapGet(" in t or "[ApiController]" in t:
            return True
    return False


class AspNet:
    def __init__(self, project: Project, builder: GraphBuilder, host):
        self.project = project
        self.root = Path(project.root)
        self.b = builder
        self.host = host
        self.st: dict = defaultdict(int)
        self.tables: dict[str, str] = {}  # entity short / fqn -> table name
        self.dbsets: dict[str, str] = {}  # DbSet property -> entity
        self.groups: dict[tuple[str, str], dict] = {}  # (file, var) -> {prefix, guards}
        self.bases: dict[str, str] = {}  # HttpClient field / local -> base address
        self.pending_http: list[dict] = []
        self.fallback_policy = False

    def run(self) -> dict:
        self._ef_tables()
        for cf in self.host._cf.values():
            self._file(cf)
        self._link_test_http()
        if self.fallback_policy:
            self.st["fallback_policy"] = "noted"
        return dict(self.st)

    def _file(self, cf) -> None:
        src = cf.src.decode("utf-8", "replace")
        if FALLBACK.search(src):
            self.fallback_policy = True
            self.st["fallback_policy_noted"] = 1
        self._controllers(cf)
        self._minimal(cf)
        self._di(cf)
        self._hosted(cf)
        self._http_clients(cf)
        self._refit(cf)
        self._tables_in_bodies(cf)
        self._tests(cf)

    # ------------------------------------------------------------------ controllers
    def _controllers(self, cf) -> None:
        for d in self.host.classes.values():
            if d.file != cf.rel:
                continue
            anns = {a[0]: a for a in d.annotations}
            is_ctrl = ("ApiController" in anns or "Controller" in anns or d.name.endswith("Controller")
                       or any(s.endswith("Controller") or s.endswith("ControllerBase") for s in d.supers))
            if not is_ctrl:
                continue
            prefix = ""
            if "Route" in anns:
                prefix = anns["Route"][1] or ""
            prefix = self._tokens(prefix, d.name, "")
            class_guards, class_anon = self._auth_from_anns(d.annotations)
            for md in self.host.members.get(d.fqn, {}).values():
                for m in md:
                    if m.kind != "method":
                        continue
                    verbs = self._http_verbs(m)
                    if not verbs:
                        continue
                    action_guards, action_anon = self._auth_from_anns(m.annotations)
                    guards = [] if (class_anon or action_anon) else list(dict.fromkeys(class_guards + action_guards))
                    for method, tmpl in verbs:
                        path = self._tokens(tmpl, d.name, m.name)
                        uri = join_path(prefix, path)
                        self._emit_route(method, uri, m.id, m.file, m.line, guards)

    def _http_verbs(self, m) -> list[tuple[str, str]]:
        out = []
        route_tmpl = None
        for name, arg, raw in m.annotations:
            if name in HTTP_ATTR:
                out.append((HTTP_ATTR[name], arg or ""))
            elif name == "Route":
                route_tmpl = arg or ""
            elif name == "AcceptVerbs":
                for v in re.findall(r'"(\w+)"', raw):
                    out.append((v.upper(), arg or ""))
        if not out and route_tmpl is not None:
            out.append(("ANY", route_tmpl))
        elif route_tmpl and out:
            out = [(meth, join_path(route_tmpl, tmpl) if tmpl else route_tmpl) for meth, tmpl in out]
        return out

    def _tokens(self, tmpl: str, controller: str, action: str) -> str:
        name = controller[:-10] if controller.endswith("Controller") else controller
        # ASP.NET Core routing is case-insensitive; bookstore clients call `/api/orders`, and `cg link`
        # matches path segments exactly, so the `[controller]` / `[action]` tokens are lowercased.
        return (tmpl or "").replace("[controller]", name.lower()).replace("[action]", (action or "").lower())

    def _auth_from_anns(self, anns) -> tuple[list[str], bool]:
        guards, anon = [], False
        for name, arg, raw in anns:
            if name == "AllowAnonymous":
                anon = True
            elif name == "Authorize":
                guards.append(self._authorize_label(raw, arg))
        return guards, anon

    def _authorize_label(self, raw: str, arg: str | None) -> str:
        pol = re.search(r'Policy\s*=\s*"([^"]+)"', raw or "")
        roles = re.search(r'Roles\s*=\s*"([^"]+)"', raw or "")
        if pol:
            return f"Authorize({pol.group(1)})"
        if roles:
            return f"Authorize({roles.group(1)})"
        if arg:
            return f"Authorize({arg})"
        return "Authorize"

    def _emit_route(self, method, uri, handler, file, line, guards) -> str:
        uri = normalize_route(uri)
        key = f"{method} {uri}"
        attrs = {"uri": uri, "method": method, "framework": "aspnetcore"}
        if guards:
            attrs["middleware"] = list(dict.fromkeys(guards))
        if self.fallback_policy:
            attrs["fallback_policy"] = True
        rid = self.b.add_node("route", key, name=key, file=file, line=line, lang="csharp",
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
        self.st["routes"] += 1
        return rid

    # ------------------------------------------------------------------ minimal APIs
    def _minimal(self, cf) -> None:
        # first pass: MapGroup assignments
        for n in walk(cf.tree.root_node):
            if n.type != "variable_declarator":
                continue
            ident = next((c for c in n.children if c.type == "identifier"), None)
            inv = next((c for c in walk(n) if c.type == "invocation_expression"), None)
            if ident is None or inv is None:
                continue
            recv, name, args = self._inv(cf, inv)
            if name != "MapGroup" or not args:
                continue
            prefix = string_lit(cf, args[0]) or ""
            parent = self.groups.get((cf.rel, recv or ""), {"prefix": "", "guards": []})
            guards = list(parent["guards"])
            self.groups[(cf.rel, text(cf, ident))] = {
                "prefix": join_path(parent["prefix"], prefix) if parent["prefix"] else normalize_route(prefix),
                "guards": guards,
            }
        for n in walk(cf.tree.root_node):
            if n.type != "invocation_expression":
                continue
            recv, name, args = self._inv(cf, n)
            line = n.start_point[0] + 1
            if name == "RequireAuthorization":
                continue
            if name not in MAP_VERBS:
                continue
            method = MAP_VERBS[name] or "ANY"
            path = string_lit(cf, args[0]) if args else ""
            group = self.groups.get((cf.rel, recv or ""), {"prefix": "", "guards": []})
            uri = join_path(group["prefix"], path or "/")
            guards = list(group["guards"])
            guards += self._chain_guards(cf, n)
            handler = self._map_handler(cf, args, uri, method, line)
            self._emit_route(method, uri, handler, cf.rel, line, guards)

        # group-level RequireAuthorization
        for n in walk(cf.tree.root_node):
            if n.type != "invocation_expression":
                continue
            recv, name, args = self._inv(cf, n)
            if name != "RequireAuthorization":
                continue
            label = self._require_label(cf, args)
            key = (cf.rel, recv or "")
            if key in self.groups:
                self.groups[key]["guards"].append(label)
                # apply to routes already emitted from this group: re-walk maps
        # second apply of group guards onto routes from that file
        for n in walk(cf.tree.root_node):
            if n.type != "invocation_expression":
                continue
            recv, name, args = self._inv(cf, n)
            if name not in MAP_VERBS:
                continue
            group = self.groups.get((cf.rel, recv or ""))
            if not group or not group["guards"]:
                continue
            method = MAP_VERBS[name] or "ANY"
            path = string_lit(cf, args[0]) if args else ""
            uri = join_path(group["prefix"], path or "/")
            rid = f"route:{method} {normalize_route(uri)}"
            node = self.b.nodes.get(rid)
            if node is None:
                continue
            extra = [g for g in group["guards"] if g not in (node.attrs.get("middleware") or [])]
            if extra:
                node.attrs["middleware"] = list(dict.fromkeys((node.attrs.get("middleware") or []) + extra))

    def _chain_guards(self, cf, inv) -> list[str]:
        """Guards on the same fluent chain: `MapPost(...).RequireAuthorization("Admin").AddEndpointFilter<T>()`."""
        guards = []
        # look at parent invocations whose receiver is this call
        parent = inv.parent
        while parent is not None:
            if parent.type == "member_access_expression":
                gp = parent.parent
                if gp is not None and gp.type == "invocation_expression":
                    _r, name, args = self._inv(cf, gp)
                    if name == "RequireAuthorization":
                        guards.append(self._require_label(cf, args))
                    elif name in ("AddEndpointFilter", "AddEndpointFilterFactory"):
                        filt = None
                        if args:
                            filt = string_lit(cf, args[0])
                        if filt is None:
                            raw = text(cf, gp)
                            m = re.search(r"AddEndpointFilter(?:Factory)?\s*<\s*([\w.]+)", raw)
                            filt = m.group(1).split(".")[-1] if m else "EndpointFilter"
                        guards.append(filt)
                    parent = gp.parent
                    continue
            parent = parent.parent
        return guards

    def _require_label(self, cf, args) -> str:
        if args:
            lit = string_lit(cf, args[0])
            if lit:
                return f"RequireAuthorization({lit})"
        return "RequireAuthorization"

    def _map_handler(self, cf, args, uri, method, line) -> str | None:
        if len(args) < 2:
            # look up enclosing Main
            return self._file_main(cf)
        handler = args[1]
        inner = next((c for c in handler.children if c.is_named), handler) if handler.type == "argument" else handler
        if inner.type in ("lambda_expression", "anonymous_method_expression"):
            stem = Path(cf.rel).stem
            ns = cf.namespace
            owner = f"{ns}.{stem}" if ns else stem
            safe = re.sub(r"[^A-Za-z0-9]+", "_", f"{method}_{uri}").strip("_")
            nid = f"method:{owner}.{safe}"
            end = inner.end_point[0] + 1
            self.b.add_node("method", f"{owner}.{safe}", name=safe, fqn=f"{owner}.{safe}",
                            file=cf.rel, line=line, end_line=end, lang="csharp", module=cf.module)
            # collect calls / table reads inside the lambda onto this handler
            body = inner
            fake = type("D", (), {"cls": owner, "types": {}, "ns": ns, "file": cf.rel})()
            self.host.cur = cf
            for c in walk(body):
                if c.type == "invocation_expression":
                    name, recv = self.host._call_parts(c)
                    if name:
                        targets = self.host._targets(name, recv, cf, None)
                        for t in targets:
                            self.b.add_edge(nid, t.id, "CALLS", cf.rel, c.start_point[0] + 1, HEURISTIC)
                    self._table_call(cf, nid, c)
            return nid
        if inner.type == "identifier":
            name = text(cf, inner)
            hits = [d for d in self.host.by_name.get(name, []) if d.kind == "method"]
            return hits[0].id if len(hits) == 1 else self._file_main(cf)
        if inner.type == "member_access_expression":
            kids = [c for c in inner.children if c.type != "."]
            if kids:
                name = text(cf, kids[-1])
                hits = [d for d in self.host.by_name.get(name, []) if d.kind == "method"]
                return hits[0].id if len(hits) == 1 else self._file_main(cf)
        return self._file_main(cf)

    def _file_main(self, cf) -> str | None:
        stem = Path(cf.rel).stem
        ns = cf.namespace
        owner = f"{ns}.{stem}" if ns else stem
        mid = f"method:{owner}.Main"
        return mid if mid in self.b.nodes else None

    def _inv(self, cf, n):
        fn = n.children[0] if n.children else None
        args_n = next((c for c in n.children if c.type == "argument_list"), None)
        args = [c for c in (args_n.children if args_n is not None else ()) if c.type == "argument"]
        recv = name = None
        if fn is not None and fn.type == "identifier":
            name = text(cf, fn)
        elif fn is not None and fn.type == "member_access_expression":
            kids = [c for c in fn.children if c.type != "."]
            if kids:
                last = kids[-1]
                if last.type == "generic_name":
                    ident = next((x for x in last.children if x.type == "identifier"), None)
                    name = text(cf, ident) if ident is not None else text(cf, last).split("<", 1)[0]
                else:
                    name = text(cf, last).split("<", 1)[0]
                if len(kids) >= 2:
                    recv_n = kids[0]
                    recv = text(cf, recv_n) if recv_n.type == "identifier" else None
                    if recv is None and recv_n.type == "invocation_expression":
                        recv = None
        elif fn is not None and fn.type == "generic_name":
            ident = next((x for x in fn.children if x.type == "identifier"), None)
            name = text(cf, ident) if ident is not None else None
        return recv, name, args

    # ------------------------------------------------------------------ DI
    def _di(self, cf) -> None:
        for n in walk(cf.tree.root_node):
            if n.type != "invocation_expression":
                continue
            recv, name, args = self._inv(cf, n)
            raw = text(cf, n)
            line = n.start_point[0] + 1
            if name in DI_ADD:
                types = re.findall(r"<\s*([\w.]+)\s*(?:,\s*([\w.]+))?\s*>", raw)
                if types:
                    a, b = types[0]
                    src = self._type_id(a, cf)
                    dst = self._type_id(b or a, cf)
                    if src and dst:
                        self.b.add_edge(src, dst, "BOUND_TO", cf.rel, line, RESOLVED, via="aspnet-di",
                                        lifetime=name.replace("Add", "").lower())
                        self.st["bindings"] += 1
            elif name == "AddHttpClient":
                types = re.findall(r"<\s*([\w.]+)\s*>", raw)
                if types:
                    tid = self._type_id(types[0], cf)
                    if tid:
                        self.st["http_clients_di"] += 1
            elif name == "AddDbContext":
                self.st["dbcontext"] += 1
        for d in self.host.decls.values():
            if d.kind != "constructor" or d.file != cf.rel:
                continue
            owner = f"class:{d.cls}" if d.cls else None
            if not owner:
                continue
            for pname, ty in d.types.items():
                tid = self._type_id(ty, cf)
                if tid:
                    self.b.add_edge(owner, tid, "INJECTS", d.file, d.line, RESOLVED, param=pname)
                    self.st["injects"] += 1

    def _type_id(self, name: str, cf) -> str | None:
        if not name:
            return None
        self.host.cur = cf
        tc = self.host._class_of_type(name, cf, None)
        return tc.id if tc is not None else (f"class:{name}" if f"class:{name}" in self.b.nodes else None)

    # ------------------------------------------------------------------ hosted
    def _hosted(self, cf) -> None:
        hosted_types = set()
        for d in self.host.classes.values():
            if d.file != cf.rel:
                continue
            if any(s.split(".")[-1] in ("BackgroundService", "IHostedService") for s in d.supers):
                hosted_types.add(d.fqn)
                exec_m = (self.host.members.get(d.fqn, {}).get("ExecuteAsync")
                          or self.host.members.get(d.fqn, {}).get("StartAsync"))
                target = exec_m[0] if exec_m else None
                if target is not None:
                    node = self.b.nodes.get(target.id)
                    if node is not None:
                        node.entry_kind = "scheduled"
                        node.attrs["hosted"] = True
                        node.attrs["framework"] = "aspnetcore"
                    self.st["hosted"] += 1
        for n in walk(cf.tree.root_node):
            if n.type != "invocation_expression":
                continue
            _r, name, _a = self._inv(cf, n)
            if name != "AddHostedService":
                continue
            raw = text(cf, n)
            m = re.search(r"<\s*([\w.]+)\s*>", raw)
            if not m:
                continue
            self.host.cur = cf
            tc = self.host._class_of_type(m.group(1), cf, None)
            if tc is None:
                continue
            exec_m = (self.host.members.get(tc.fqn, {}).get("ExecuteAsync")
                      or self.host.members.get(tc.fqn, {}).get("StartAsync"))
            if exec_m:
                node = self.b.nodes.get(exec_m[0].id)
                if node is not None:
                    node.entry_kind = "scheduled"
                    node.attrs["hosted"] = True

    # ------------------------------------------------------------------ EF tables
    def _ef_tables(self) -> None:
        configs: dict[str, str] = {}
        for cf in self.host._cf.values():
            src = cf.src.decode("utf-8", "replace")
            for m in re.finditer(r'Entity\s*<\s*(\w+)\s*>\s*\(\s*\)\s*\.\s*ToTable\s*\(\s*"([^"]+)"', src):
                configs[m.group(1)] = m.group(2)
            for m in re.finditer(r'ToTable\s*\(\s*"([^"]+)"', src):
                # IEntityTypeConfiguration class: look at generic arg
                pass
            for d in self.host.classes.values():
                if d.file != cf.rel:
                    continue
                for s in d.supers:
                    if "IEntityTypeConfiguration" in s:
                        em = re.search(r"IEntityTypeConfiguration\s*<\s*(\w+)", s)
                        tm = re.search(r'ToTable\s*\(\s*"([^"]+)"', src)
                        if em and tm:
                            configs[em.group(1)] = tm.group(1)
        for cf in self.host._cf.values():
            for d in self.host.classes.values():
                if d.file != cf.rel:
                    continue
                table_ann = next((a[1] for a in d.annotations if a[0] == "Table" and a[1]), None)
                if table_ann:
                    self.tables[d.name] = table_ann
                    self.tables[d.fqn] = table_ann
            for n in walk(cf.tree.root_node):
                if n.type != "property_declaration":
                    continue
                raw = text(cf, n)
                m = re.search(r"DbSet\s*<\s*(\w+)\s*>\s+(\w+)", raw)
                if not m:
                    continue
                entity, prop = m.group(1), m.group(2)
                self.dbsets[prop] = entity
                table = configs.get(entity) or self.tables.get(entity) or prop
                self.tables[entity] = table
                self.tables[prop] = table
                self.b.add_node("table", table, name=table, lang="csharp",
                                attrs={"orm": "efcore", "entity": entity})
                self.st["tables"] += 1

    def _tables_in_bodies(self, cf) -> None:
        owners = []
        for d in self.host.bodies:
            if d.file == cf.rel:
                owners.append(d)
        # also lambda handlers created for this file
        extra = [n for n in self.b.nodes.values()
                 if n.lang == "csharp" and n.file == cf.rel and n.kind == "method"]
        seen = set()
        for d in owners:
            seen.add(d.id)
            node = None
            methods, _ = self.host._spans(cf)
            node = methods.get(d.line)
            body = None
            if node is not None:
                body = next((c for c in node.children if c.type in ("block", "arrow_expression_clause")), None)
            if d.name == "Main" and cf.top_level:
                continue  # MapGet lambdas own their table calls; Main would otherwise cover the whole file
            if body is None:
                continue
            wrote = False
            for c in walk(body):
                if c.type != "invocation_expression":
                    continue
                if self._table_call(cf, d.id, c):
                    wrote = True
            if wrote:
                pass
        for n in extra:
            if n.id in seen:
                continue
            # lambda handler bodies already scanned in _map_handler for calls; scan tables again
            pass
        # scan whole file for table calls attributed to innermost method
        for c in walk(cf.tree.root_node):
            if c.type != "invocation_expression":
                continue
            owner = self._owner_at(cf, c.start_point[0] + 1)
            if owner:
                self._table_call(cf, owner, c)

    def _table_call(self, cf, owner: str, inv) -> bool:
        recv, name, args = self._inv(cf, inv)
        raw = text(cf, inv)
        entity = None
        # db.Books.Where / _db.Books.Add
        m = re.search(r"\.(\w+)\s*\.\s*" + re.escape(name or "") + r"\b", raw)
        prop = None
        fn = inv.children[0] if inv.children else None
        if fn is not None and fn.type == "member_access_expression":
            kids = [c for c in fn.children if c.type != "."]
            if kids and kids[0].type == "member_access_expression":
                inner = [c for c in kids[0].children if c.type != "."]
                if inner:
                    prop = text(cf, inner[-1])
            elif recv and recv in self.dbsets:
                prop = recv
        if prop and prop in self.dbsets:
            entity = self.dbsets[prop]
        if entity is None:
            # Set<Book>()
            sm = re.search(r"Set\s*<\s*(\w+)\s*>", raw)
            if sm:
                entity = sm.group(1)
        if entity is None:
            return False
        table = self.tables.get(entity)
        if not table:
            return False
        line = inv.start_point[0] + 1
        if name in LINQ_WRITE or name == "SaveChanges" or name == "SaveChangesAsync":
            self.b.add_edge(owner, f"table:{table}", "WRITES_TABLE", cf.rel, line, HEURISTIC)
            self.st["writes"] += 1
            return True
        if name in LINQ_READ or name in ("Find", "FindAsync"):
            self.b.add_edge(owner, f"table:{table}", "READS_TABLE", cf.rel, line, HEURISTIC)
            self.st["reads"] += 1
            return True
        return False

    def _owner_at(self, cf, line: int) -> str | None:
        best = None
        for d in self.host.decls.values():
            if d.file != cf.rel or d.kind not in ("method", "constructor"):
                continue
            if d.line <= line <= d.end:
                span = d.end - d.line
                if best is None or span < best[0]:
                    best = (span, d.id)
        # lambda handlers created for MapGet / MapPost / ...
        for n in self.b.nodes.values():
            if n.lang != "csharp" or n.file != cf.rel or n.kind != "method":
                continue
            end = n.end_line or n.line
            if n.line and end and n.line <= line <= end:
                span = end - n.line
                if best is None or span < best[0]:
                    best = (span, n.id)
        if best:
            return best[1]
        return self._file_main(cf)

    # ------------------------------------------------------------------ HTTP clients
    def _http_clients(self, cf) -> None:
        src = cf.src.decode("utf-8", "replace")
        for m in re.finditer(r'BaseAddress\s*=\s*new\s+Uri\s*\(\s*"([^"]+)"', src):
            self.bases[cf.rel] = m.group(1).rstrip("/")
        for m in re.finditer(r'BaseAddress\s*=\s*"([^"]+)"', src):
            self.bases[cf.rel] = m.group(1).rstrip("/")
        for d in self.host.bodies:
            if d.file != cf.rel:
                continue
            methods, _ = self.host._spans(cf)
            node = methods.get(d.line)
            body = cf.tree.root_node if d.name == "Main" else (
                next((c for c in node.children if c.type in ("block", "arrow_expression_clause")), None)
                if node is not None else None)
            if body is None:
                continue
            for c in walk(body):
                if c.type != "invocation_expression":
                    continue
                recv, name, args = self._inv(cf, c)
                if name not in HTTP_CLIENT:
                    continue
                method = HTTP_CLIENT[name] or "GET"
                path = string_lit(cf, args[0]) if args else None
                if not path:
                    continue
                origin = None
                raw = path
                base = self.bases.get(cf.rel)
                if "://" in path:
                    origin = path.split("://", 1)[0] + "://" + path.split("://", 1)[1].split("/", 1)[0]
                    pth = "/" + path.split("://", 1)[1].split("/", 1)[-1] if "/" in path.split("://", 1)[1] else "/"
                else:
                    pth = path if path.startswith("/") else "/" + path
                    if base:
                        origin = base
                        raw = base + pth
                pth = normalize_route(pth.split("?", 1)[0])
                line = c.start_point[0] + 1
                if d.test or cf.test:
                    self.pending_http.append({"src": d.id, "method": method, "path": pth, "file": cf.rel,
                                              "line": line, "via": "web-application-factory"})
                    continue
                key = f"{method} {pth}" if origin is None else f"{method} {origin}{pth}"
                nid = self.b.add_node("http", key, key, fqn=key, lang="csharp",
                                      attrs={"method": method, "path": pth, "client": "http-client",
                                             "origin": origin, "origin_kind": "api" if origin is None else "other"})
                self.b.add_edge(d.id, nid, "HTTP_CALLS", cf.rel, line, HEURISTIC, client="http-client", url=raw)
                self.st["http_clients"] += 1

    def _refit(self, cf) -> None:
        for d in self.host.classes.values():
            if d.file != cf.rel or d.cs_kind != "interface":
                continue
            for ms in self.host.members.get(d.fqn, {}).values():
                for m in ms:
                    for name, arg, raw in m.annotations:
                        if name not in REFIT or not arg:
                            continue
                        method = REFIT[name]
                        pth = normalize_route(arg)
                        key = f"{method} {pth}"
                        nid = self.b.add_node("http", key, key, fqn=key, lang="csharp",
                                              attrs={"method": method, "path": pth, "client": "refit",
                                                     "origin": None, "origin_kind": "api"})
                        self.b.add_edge(m.id, nid, "HTTP_CALLS", m.file, m.line, HEURISTIC, client="refit")
                        self.st["refit"] += 1

    # ------------------------------------------------------------------ tests
    def _tests(self, cf) -> None:
        if not cf.test and not any(
                a[0] in TEST_ATTR for d in self.host.decls.values() if d.file == cf.rel for a in d.annotations):
            # still pick up files that use WebApplicationFactory
            src = cf.src.decode("utf-8", "replace")
            if "WebApplicationFactory" not in src and not cf.test:
                return
        for d in self.host.decls.values():
            if d.file != cf.rel or d.kind != "method":
                continue
            fw = None
            for name, _a, _r in d.annotations:
                if name in TEST_ATTR:
                    fw = TEST_ATTR[name]
                    break
            if fw is None:
                continue
            node = self.b.nodes.get(d.id)
            if node is not None:
                node.entry_kind = "test"
                node.attrs["framework"] = fw
                node.attrs["test"] = True
            self.st["tests"] += 1
            methods, _ = self.host._spans(cf)
            syn = methods.get(d.line)
            body = next((c for c in syn.children if c.type in ("block", "arrow_expression_clause")), None) if syn else None
            if body is None:
                continue
            for c in walk(body):
                if c.type != "invocation_expression":
                    continue
                _r, name, args = self._inv(cf, c)
                verb = {"GetAsync": "GET", "PostAsync": "POST", "PutAsync": "PUT", "PatchAsync": "PATCH",
                        "DeleteAsync": "DELETE", "GetFromJsonAsync": "GET", "PostAsJsonAsync": "POST",
                        "PutAsJsonAsync": "PUT"}.get(name or "")
                if not verb or not args:
                    continue
                path = string_lit(cf, args[0])
                if not path:
                    continue
                pth = path.split("?", 1)[0]
                if "://" in pth:
                    pth = "/" + pth.split("://", 1)[1].split("/", 1)[-1]
                self.pending_http.append({"src": d.id, "method": verb, "path": normalize_route(pth),
                                          "file": cf.rel, "line": c.start_point[0] + 1,
                                          "via": "web-application-factory"})

    def _link_test_http(self) -> None:
        routes = [n for n in self.b.nodes.values() if n.kind == "route"]
        for hit in self.pending_http:
            match = self._match_route(hit["method"], hit["path"], routes)
            if match is None:
                continue
            self.b.add_edge(hit["src"], match.id, "TEST_HTTP", hit["file"], hit["line"], HEURISTIC,
                            via=hit["via"])
            self.st["test_http"] += 1

    def _match_route(self, method: str, path: str, routes):
        path = normalize_route(path)
        exact = [r for r in routes if (r.attrs or {}).get("method") in (method, "ANY")
                 and (r.attrs or {}).get("uri") == path]
        if exact:
            return exact[0]
        for r in routes:
            if (r.attrs or {}).get("method") not in (method, "ANY"):
                continue
            uri = (r.attrs or {}).get("uri") or ""
            if self._path_match(uri, path):
                return r
        return None

    def _path_match(self, tmpl: str, path: str) -> bool:
        a, b = tmpl.strip("/").split("/"), path.strip("/").split("/")
        if len(a) != len(b):
            return False
        for x, y in zip(a, b):
            if x.startswith("{") and x.endswith("}"):
                continue
            if x != y:
                return False
        return True
