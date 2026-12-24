"""C# language plugin (heuristic).

Declarations use the same dotted id shape as Java, so a later scip-dotnet exact layer can map
compiler symbols onto them:

    class:Bookstore.Pricing.PricingService     class, record, struct, interface, enum (attrs.cs_kind)
    method:Bookstore.Pricing.PricingService.LineTotal
    constructor:Bookstore.Pricing.PricingService.<init>
    property:Bookstore.Data.Book.Title
    enum_case:Bookstore.Data.Color.Red
    namespace:Bookstore.Pricing
    file:csharp:<repo-relative path>

Partial classes merge onto one type node. Calls (`CALLS`) bind by receiver type, `using` /
`global using`, the same namespace, then a unique name. Labelled `heuristic`.
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ...core.fsutil import keep_file
from ...core.model import EXACT, HEURISTIC
from ...core.paths import rules as path_rules
from ...core.plugin import GraphBuilder, LanguagePlugin, Project
from ...core.jobs import map_ordered
from ...core.syntax_errors import merge, tree_spans
from ..native.ts import TreeSitterMissing
from .projects import module_of, project_references, source_projects

EXTS = (".cs",)
MAX_CANDIDATES = 5
CLASSISH = ("class_declaration", "record_declaration", "struct_declaration",
            "interface_declaration", "enum_declaration")
KIND_OF = {"class_declaration": "class", "record_declaration": "record", "struct_declaration": "struct",
           "interface_declaration": "interface", "enum_declaration": "enum"}
TEST_PATH = ("/tests/", "/test/", ".tests/", ".test/")


def parser():
    try:
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp as m
    except ImportError as e:  # pragma: no cover - depends on the environment
        raise TreeSitterMissing(
            f"tree-sitter grammar for csharp not installed ({e}); pip install tree-sitter tree-sitter-c-sharp") from e
    return Parser(Language(m.language()))


_CS_TLS = threading.local()


def _thread_parser():
    p = getattr(_CS_TLS, "parser", None)
    if p is None:
        _CS_TLS.parser = p = parser()
    return p


def _as_utf8(raw: bytes) -> tuple[bytes, bool]:
    try:
        raw.decode("utf-8")
        return raw, True
    except UnicodeDecodeError:
        return raw.decode("latin-1").encode("utf-8"), False


def _parse_cs_file(payload: tuple) -> dict:
    root, rel = payload
    try:
        raw = (Path(root) / rel).read_bytes()
    except OSError:
        return {"rel": rel, "kind": "failed"}
    src, utf8 = _as_utf8(raw)
    try:
        tree = _thread_parser().parse(src)
    except Exception:
        return {"rel": rel, "kind": "failed"}
    err = merge(tree_spans(tree.root_node)) if tree.root_node.has_error else None
    return {"rel": rel, "kind": "ok", "src": src, "utf8": utf8, "cf": CFile(rel, src, tree), "err": err}


def source_files(root: Path, project=None) -> list[str]:
    rules = path_rules(project, "csharp")
    out = []
    for dp, dn, fn in os.walk(root):
        rd = os.path.relpath(dp, root).replace(os.sep, "/")
        rd = "" if rd == "." else rd
        dn[:] = sorted(rules.prune(rd, dn, dot=True))
        for f in sorted(fn):
            if f.endswith(EXTS):
                rel = f"{rd}/{f}" if rd else f
                if keep_file(os.path.join(dp, f)) and not rules.excluded(rel):
                    out.append(rel)
    return out


def walk(n):
    yield n
    for c in n.children:
        yield from walk(c)


@dataclass
class Decl:
    id: str
    kind: str
    name: str
    fqn: str
    file: str
    line: int
    end: int
    cls: str | None = None
    supers: list = field(default_factory=list)
    annotations: list = field(default_factory=list)  # (simple name, first string arg or None, raw text)
    modifiers: set = field(default_factory=set)
    types: dict = field(default_factory=dict)
    cs_kind: str | None = None
    ret: str | None = None
    test: bool = False
    ns: str = ""


class CFile:
    def __init__(self, rel: str, src: bytes, tree):
        self.rel, self.src, self.tree = rel, src, tree
        self.namespace = ""
        self.usings: list[str] = []
        self.aliases: dict[str, str] = {}
        self.static_usings: list[str] = []
        self.global_usings: list[tuple] = []  # collected then applied project-wide
        self.test = any(p in f"/{rel.lower()}" for p in TEST_PATH) or rel.lower().endswith("tests.cs")
        self.module: str | None = None
        self.top_level = False


class CsharpPlugin(LanguagePlugin):
    name = "csharp"

    def detect(self, project: Project) -> bool:
        self._files = source_files(project.root, project)
        return bool(self._files)

    def t(self, n) -> str:
        return self.cur.src[n.start_byte:n.end_byte].decode("utf-8", "replace")

    def index(self, project: Project, builder: GraphBuilder, frameworks) -> dict:
        t0 = time.time()
        parser()
        self.b = builder
        self.root = Path(project.root)
        files = getattr(self, "_files", None) or source_files(self.root, project)
        files = sorted(files)
        self.projects = source_projects(self.root, project)
        self.decls: dict[str, Decl] = {}
        self.by_name: dict[str, list[Decl]] = defaultdict(list)
        self.classes: dict[str, Decl] = {}
        self.class_short: dict[str, list[Decl]] = defaultdict(list)
        self.members: dict[str, dict[str, list[Decl]]] = defaultdict(lambda: defaultdict(list))
        self.props: dict[str, dict[str, str]] = defaultdict(dict)
        self.calls: list[tuple] = []
        self.news: list[tuple] = []
        self.bodies: list[Decl] = []
        self.st: dict = defaultdict(int)
        cfiles, failed, errs = [], [], {}
        t_parse = time.perf_counter()
        root_s = str(self.root)
        for rec in map_ordered(_parse_cs_file, [(root_s, rel) for rel in files], processes=False):
            rel = rec["rel"]
            if rec["kind"] != "ok":
                failed.append(rel)
                continue
            if not rec["utf8"]:
                self.st["non_utf8_files"] += 1
            if rec["err"] is not None:
                self.st["files_with_syntax_errors"] += 1
                errs[rel] = rec["err"]
            cf = rec["cf"]
            cf.module = module_of(rel, self.projects)
            cfiles.append(cf)
        parse_s = time.perf_counter() - t_parse
        self._cf = {cf.rel: cf for cf in cfiles}
        global_usings: list[tuple] = []
        for cf in cfiles:
            self.cur = cf
            self._header(cf)
            global_usings.extend(cf.global_usings)
        for cf in cfiles:
            for kind, value in global_usings:
                if kind == "ns" and value not in cf.usings:
                    cf.usings.append(value)
                elif kind == "alias":
                    cf.aliases.setdefault(value[0], value[1])
                elif kind == "static" and value not in cf.static_usings:
                    cf.static_usings.append(value)
        self._emit_modules()
        for cf in cfiles:
            self.cur = cf
            self._file_node(cf)
            self._decls(cf.tree.root_node, cf, None, cf.namespace)
        for cf in cfiles:
            self.cur = cf
            self._collect_refs(cf)
        self._resolve_calls()
        self._hierarchy()
        self.file_report = {"seen": [cf.rel for cf in cfiles] + failed, "parse_failed": failed, "syntax_errors": errs}
        mode = self._exact(project, files)
        self.program = self
        st = dict(self.st)
        st.update({"mode": mode, "files": len(cfiles), "declarations": len(self.decls),
                   "seconds": round(time.time() - t0, 2),
                   "timings": {"parse_extract": round(parse_s, 4),
                               "resolve": round(time.time() - t0 - parse_s, 4)}})
        return st

    def _exact(self, project: Project, files: list[str]) -> str:
        from .exact import ExactLayer, find_index
        t1 = time.time()
        path, info = find_index(project, files)
        mode = "heuristic"
        if path is not None:
            sst: dict = {}
            try:
                layer = ExactLayer(self)
                if layer.apply(path, sst):
                    mode = "scip"
                else:
                    info["status"] = info.get("status") or "the SCIP index has no C# documents"
            except Exception as e:  # noqa: BLE001
                info["status"] = f"SCIP import failed ({type(e).__name__}: {e})"
            for k in ("exact_vs_heuristic", "scip_documents", "scip_files", "scip_defs_matched",
                      "scip_defs_unmatched", "scip_defs_unmatched_samples", "scip_references",
                      "scip_refs_external"):
                if k in sst:
                    self.st[k] = sst[k]
            if sst.get("scip_warning"):
                info["warning"] = sst["scip_warning"]
        info["seconds"] = round(time.time() - t1, 2)
        self.st["scip"] = info
        return mode

    def _emit_modules(self) -> None:
        for rel in self.projects:
            mid = self.b.add_node("module", f"csharp:{rel}", name=Path(rel).stem, file=rel, line=1,
                                  lang="csharp", attrs={"csproj": rel})
            for ref in project_references(self.root, rel):
                rid = self.b.add_node("module", f"csharp:{ref}", name=Path(ref).stem, file=ref, line=1,
                                      lang="csharp", attrs={"csproj": ref})
                self.b.add_edge(mid, rid, "IMPORTS", rel, 1, EXACT)

    def _file_node(self, cf: CFile) -> str:
        attrs = {"test": True} if cf.test else {}
        fid = self.b.add_node("file", f"csharp:{cf.rel}", name=cf.rel, file=cf.rel, line=1, lang="csharp",
                              module=cf.module, attrs=attrs)
        if cf.namespace:
            nid = self.b.add_node("namespace", cf.namespace, name=cf.namespace, fqn=cf.namespace,
                                  file=cf.rel, line=1, lang="csharp", module=cf.module)
            self.b.add_edge(fid, nid, "CONTAINS", cf.rel, 1, EXACT)
        if cf.module:
            self.b.add_edge(fid, f"module:csharp:{self._csproj_for(cf.module)}", "CONTAINS", cf.rel, 1, EXACT)
        return fid

    def _csproj_for(self, module: str) -> str:
        for rel in self.projects:
            d = str(Path(rel).parent).replace("\\", "/")
            if d == ".":
                d = "."
            if (module == "." and d == ".") or module == d:
                return rel
        return self.projects[0] if self.projects else module

    def _header(self, cf: CFile) -> None:
        for c in cf.tree.root_node.children:
            if c.type == "file_scoped_namespace_declaration":
                q = next((x for x in c.children if x.type in ("qualified_name", "identifier")), None)
                cf.namespace = self.t(q) if q else ""
                for ch in c.children:
                    if ch.type == "using_directive":
                        self._using(cf, ch)
            elif c.type == "namespace_declaration" and not cf.namespace:
                q = next((x for x in c.children if x.type in ("qualified_name", "identifier")), None)
                cf.namespace = self.t(q) if q else ""
            elif c.type == "using_directive":
                self._using(cf, c)
            elif c.type == "global_statement":
                cf.top_level = True

    def _using(self, cf: CFile, n) -> None:
        text = self.t(n)
        glob = text.lstrip().startswith("global ")
        static = " static " in f" {text} "
        alias = None
        target = None
        for ch in n.children:
            if ch.type == "identifier" and alias is None and "=" in text:
                alias = self.t(ch)
            elif ch.type in ("qualified_name", "identifier"):
                target = self.t(ch)
            elif ch.type == "name_equals":
                ident = next((x for x in ch.children if x.type == "identifier"), None)
                if ident is not None:
                    alias = self.t(ident)
        if target is None:
            return
        rec = ("alias", (alias, target)) if alias else (("static", target) if static else ("ns", target))
        if glob:
            cf.global_usings.append(rec)
            return
        if rec[0] == "alias":
            cf.aliases[alias] = target
        elif rec[0] == "static":
            cf.static_usings.append(target)
        else:
            cf.usings.append(target)

    def _decls(self, n, cf: CFile, cls: Decl | None, ns: str) -> None:
        for c in n.children:
            if c.type == "namespace_declaration":
                q = next((x for x in c.children if x.type in ("qualified_name", "identifier")), None)
                inner = self.t(q) if q else ns
                body = next((x for x in c.children if x.type == "declaration_list"), c)
                self._decls(body, cf, cls, inner)
            elif c.type == "file_scoped_namespace_declaration":
                self._decls(c, cf, cls, cf.namespace or ns)
            elif c.type in CLASSISH:
                self._type_decl(c, cf, cls, ns)
            elif c.type in ("method_declaration", "local_function_statement") and cls:
                self._callable(c, cf, cls, "method")
            elif c.type == "constructor_declaration" and cls:
                self._callable(c, cf, cls, "constructor")
            elif c.type == "property_declaration" and cls:
                self._property(c, cf, cls)
            elif c.type == "field_declaration" and cls:
                self._fields(c, cf, cls)
            elif c.type == "enum_member_declaration" and cls:
                self._enum_const(c, cf, cls)
            elif c.type == "record_declaration" and cls is None:
                self._type_decl(c, cf, cls, ns)
            else:
                self._decls(c, cf, cls, ns)
        if n.type == "compilation_unit" and cf.top_level:
            self._top_level(cf)

    def _top_level(self, cf: CFile) -> None:
        stem = Path(cf.rel).stem
        ns = cf.namespace
        fq_cls = f"{ns}.{stem}" if ns else stem
        if fq_cls not in self.classes:
            dc = Decl(f"class:{fq_cls}", "class", stem, fq_cls, cf.rel, 1, 1, None, [], [], set(),
                      cs_kind="class", test=cf.test, ns=ns)
            self._add_decl(dc, cf)
        cls = self.classes[fq_cls]
        mid = f"method:{fq_cls}.Main"
        if mid not in self.decls:
            md = Decl(mid, "method", "Main", f"{fq_cls}.Main", cf.rel, 1,
                      cf.tree.root_node.end_point[0] + 1, fq_cls, [], [], set(), test=cf.test, ns=ns)
            self._add_decl(md, cf)
            self.bodies.append(md)

    def _type_decl(self, c, cf: CFile, cls: Decl | None, ns: str) -> None:
        nm = self._name(c)
        if not nm:
            self._decls(c, cf, cls, ns)
            return
        prefix = cls.fqn if cls else ns
        fq = f"{prefix}.{nm}" if prefix else nm
        anns, mods = self._annotations(c)
        supers = self._supers(c)
        jk = KIND_OF[c.type]
        existing = self.classes.get(fq)
        if existing is not None:
            dc = existing
            dc.supers = list(dict.fromkeys(dc.supers + supers))
            dc.annotations = dc.annotations or anns
            dc.modifiers |= mods
        else:
            dc = Decl(f"class:{fq}", "class", nm, fq, cf.rel, c.start_point[0] + 1, c.end_point[0] + 1,
                      cls.fqn if cls else None, supers, anns, mods, cs_kind=jk, test=cf.test, ns=ns)
            self._add_decl(dc, cf)
        if c.type == "record_declaration":
            params = next((x for x in c.children if x.type == "parameter_list"), None)
            for name, ty in self._params(params).items():
                self._prop_node(dc, name, ty, cf, params or c)
        body = next((x for x in c.children if x.type in ("declaration_list", "enum_member_declaration_list")), None)
        if body is not None:
            self._decls(body, cf, dc, ns)
        if jk not in ("interface", "enum") and "<init>" not in self.members.get(fq, {}):
            self._callable_decl(dc, "<init>", "constructor", dc.line, dc.end, cf, {}, set(), [], source=False)

    def _callable(self, c, cf: CFile, cls: Decl, kind: str) -> None:
        nm = "<init>" if kind == "constructor" else self._name(c)
        if not nm:
            return
        anns, mods = self._annotations(c)
        params = next((x for x in c.children if x.type == "parameter_list"), None)
        types = self._params(params)
        ret = self._return_type(c) if kind == "method" else None
        dc = self._callable_decl(cls, nm, kind, c.start_point[0] + 1, c.end_point[0] + 1, cf, types, mods, anns,
                                 ret=ret)
        self._locals_into(c, dc.types)

    def _callable_decl(self, cls: Decl, name: str, kind: str, line: int, end: int, cf: CFile, types: dict,
                       mods: set, anns: list, source: bool = True, ret: str | None = None) -> Decl:
        fq = f"{cls.fqn}.{name}" if kind == "method" else f"{cls.fqn}.<init>"
        nid = f"method:{cls.fqn}.{name}" if kind == "method" else f"constructor:{cls.fqn}.<init>"
        existing = self.decls.get(nid)
        if existing is not None and kind == "method":
            existing.types.update(types)
            if source:
                self.bodies.append(existing)
            return existing
        dc = Decl(nid, kind, name if kind == "method" else "<init>", fq, cf.rel, line, end, cls.fqn, [],
                  anns, mods, types=dict(types), ret=ret, test=cf.test, ns=cls.ns)
        self._add_decl(dc, cf)
        if source:
            self.bodies.append(dc)
        return dc

    def _property(self, c, cf: CFile, cls: Decl) -> None:
        nm = self._name(c)
        ty = self._return_type(c)
        if nm:
            self._prop_node(cls, nm, ty or "object", cf, c)

    def _fields(self, c, cf: CFile, cls: Decl) -> None:
        ty = None
        vd = next((x for x in c.children if x.type == "variable_declaration"), None)
        if vd is not None:
            ty_n = next((x for x in vd.children if x.type in (
                "identifier", "qualified_name", "generic_name", "predefined_type", "nullable_type",
                "array_type")), None)
            ty = self.t(ty_n) if ty_n is not None else None
            for d in vd.children:
                if d.type != "variable_declarator":
                    continue
                nm = self._name(d)
                if nm and ty:
                    self._prop_node(cls, nm, ty, cf, d)

    def _prop_node(self, cls: Decl, name: str, ty: str, cf: CFile, n) -> None:
        if name in self.props[cls.fqn]:
            return
        line = n.start_point[0] + 1
        pid = self.b.add_node("property", f"{cls.fqn}.{name}", name=name, fqn=f"{cls.fqn}.{name}",
                              file=cf.rel, line=line, end_line=n.end_point[0] + 1, module=cf.module,
                              lang="csharp", attrs={"type": ty.split("<")[0], **({"test": True} if cf.test else {})})
        self.b.add_edge(cls.id, pid, "CONTAINS", cf.rel, line, EXACT)
        self.props[cls.fqn][name] = ty
        cls.types.setdefault(name, ty)

    def _enum_const(self, c, cf: CFile, cls: Decl) -> None:
        nm = self._name(c)
        if not nm:
            return
        line = c.start_point[0] + 1
        nid = self.b.add_node("enum_case", f"{cls.fqn}.{nm}", name=nm, fqn=f"{cls.fqn}.{nm}", file=cf.rel,
                              line=line, end_line=c.end_point[0] + 1, module=cf.module, lang="csharp",
                              attrs={"test": True} if cf.test else {})
        self.b.add_edge(cls.id, nid, "CONTAINS", cf.rel, line, EXACT)

    def _add_decl(self, d: Decl, cf: CFile) -> None:
        attrs = {}
        if d.cs_kind:
            attrs["cs_kind"] = d.cs_kind
        if d.test:
            attrs["test"] = True
        for a in ("static", "abstract", "partial", "sealed"):
            if a in d.modifiers:
                attrs[a] = True
        if d.annotations:
            attrs["annotations"] = [a[0] for a in d.annotations][:12]
        if d.kind == "class":
            if d.fqn in self.classes:
                return
            self.classes[d.fqn] = d
            self.class_short[d.name].append(d)
        key = d.id.split(":", 1)[1]
        self.b.add_node(d.kind, key, name=d.name, fqn=d.fqn, file=d.file, line=d.line, end_line=d.end,
                        module=cf.module, lang="csharp", attrs=attrs)
        self.decls[d.id] = d
        if d.kind == "class":
            if d.cls:
                self.b.add_edge(f"class:{d.cls}", d.id, "CONTAINS", d.file, d.line, EXACT)
            elif d.ns:
                self.b.add_edge(f"namespace:{d.ns}", d.id, "CONTAINS", d.file, d.line, EXACT)
            return
        self.by_name[d.name].append(d)
        if d.cls:
            self.members[d.cls][d.name].append(d)
            self.b.add_edge(f"class:{d.cls}", d.id, "CONTAINS", d.file, d.line, EXACT)

    def _collect_refs(self, cf: CFile) -> None:
        methods, types = self._spans(cf)
        for d in self.bodies:
            if d.file != cf.rel:
                continue
            node = methods.get(d.line)
            if node is None and d.name == "Main":
                self._refs(cf.tree.root_node, d.id, d, cf)
                continue
            if node is None:
                continue
            body = next((c for c in node.children if c.type in ("block", "arrow_expression_clause")), None)
            if body is not None:
                self._refs(body, d.id, d, cf)
        for d in list(self.classes.values()):
            if d.file == cf.rel:
                node = types.get(d.line)
                if node is not None:
                    self._class_level_refs(d, cf, node)

    def _spans(self, cf: CFile):
        methods, types = {}, {}
        for n in walk(cf.tree.root_node):
            if n.type in ("method_declaration", "constructor_declaration", "local_function_statement"):
                methods[n.start_point[0] + 1] = n
            elif n.type in CLASSISH:
                types[n.start_point[0] + 1] = n
        return methods, types

    def _class_level_refs(self, d: Decl, cf: CFile, node) -> None:
        for n in walk(node):
            if n.type == "object_creation_expression":
                ty = self._created_type(n)
                if ty:
                    self.news.append((d.id, ty, n.start_point[0] + 1, cf, d))

    def _refs(self, n, owner: str, decl: Decl, cf: CFile) -> None:
        for c in walk(n):
            if c.type == "invocation_expression":
                name, recv = self._call_parts(c)
                if name:
                    self.calls.append((owner, name, recv, c.start_point[0] + 1, cf, decl))
            elif c.type == "object_creation_expression":
                ty = self._created_type(c)
                if ty:
                    self.news.append((owner, ty, c.start_point[0] + 1, cf, decl))

    def _call_parts(self, n):
        fn = n.children[0] if n.children else None
        if fn is None:
            return None, None
        if fn.type == "identifier":
            return self.t(fn), None
        if fn.type == "member_access_expression":
            kids = [c for c in fn.children if c.type != "."]
            if len(kids) >= 2 and kids[-1].type in ("identifier", "generic_name"):
                name = self.t(kids[-1]).split("<", 1)[0]
                return name, kids[0]
            if kids and kids[-1].type == "generic_name":
                ident = next((x for x in kids[-1].children if x.type == "identifier"), None)
                return (self.t(ident) if ident else None), kids[0] if len(kids) > 1 else None
        if fn.type == "generic_name":
            ident = next((x for x in fn.children if x.type == "identifier"), None)
            return (self.t(ident) if ident else None), None
        return None, None

    def _created_type(self, n) -> str | None:
        ty = next((c for c in n.children if c.type in (
            "identifier", "qualified_name", "generic_name", "alias_qualified_name")), None)
        if ty is None:
            return None
        text = self.t(ty).split("<", 1)[0]
        return text

    def _resolve_calls(self) -> None:
        for owner, name, recv, line, cf, decl in self.calls:
            self.cur = cf
            targets = self._targets(name, recv, cf, decl)
            how = self._how or "name"
            conf = HEURISTIC
            binding = how
            for t in targets:
                extra = {"binding": binding}
                if how == "candidate":
                    extra["candidate"] = len(targets)
                self.b.add_edge(owner, t.id, "CALLS", cf.rel, line, conf, **extra)
                self.st["calls"] += 1
        for owner, ty, line, cf, decl in self.news:
            self.cur = cf
            tc = self._class_of_type(ty, cf, decl)
            if tc is None:
                continue
            self.b.add_edge(owner, tc.id, "INSTANTIATES", cf.rel, line, HEURISTIC)
            ctor = f"constructor:{tc.fqn}.<init>"
            if ctor in self.decls:
                self.b.add_edge(owner, ctor, "CALLS", cf.rel, line, HEURISTIC, binding="constructor")

    def _hierarchy(self) -> None:
        for dc in self.classes.values():
            cf = self._cf.get(dc.file)
            if cf is None:
                continue
            self.cur = cf
            for i, s in enumerate(dc.supers):
                sc = self._class_of_type(s, cf, dc)
                if sc is None or sc.id == dc.id:
                    continue
                kind = "IMPLEMENTS" if sc.cs_kind == "interface" else "EXTENDS"
                if dc.cs_kind == "interface":
                    kind = "EXTENDS"
                self.b.add_edge(dc.id, sc.id, kind, dc.file, dc.line, HEURISTIC)
                for name, ms in self.members.get(dc.fqn, {}).items():
                    base = self._member(sc, name)
                    if not base:
                        continue
                    edge = "IMPLEMENTED_BY" if sc.cs_kind == "interface" else "OVERRIDDEN_BY"
                    for b in base:
                        for m in ms:
                            self.b.add_edge(b.id, m.id, edge, m.file, m.line, HEURISTIC)

    def _targets(self, name: str, recv, cf: CFile, decl: Decl | None) -> list[Decl]:
        self._how = None
        if recv is None:
            return self._unqualified(name, cf, decl)
        ty, how = self._recv_type(recv, cf, decl)
        if how in ("type", "chain", "local", "field", "this", "base") and ty:
            tc = self._class_of_type(ty, cf, decl)
            if tc is not None:
                r = self._member(tc, name)
                if r:
                    self._how = "this" if how == "this" else "receiver"
                    return self._uniq(r)
            return []
        return self._by_unique_name(name)

    def _unqualified(self, name: str, cf: CFile, decl: Decl | None) -> list[Decl]:
        for tc in self._enclosing(decl):
            r = self._member(tc, name)
            if r:
                self._how = "this"
                return self._uniq(r)
        for fq in cf.static_usings:
            tc = self.classes.get(fq) or self._class_of(fq.split(".")[-1], cf, decl)
            if tc is not None:
                r = self._member(tc, name)
                if r:
                    self._how = "using"
                    return self._uniq(r)
        return self._by_unique_name(name)

    def _by_unique_name(self, name: str) -> list[Decl]:
        if len(name) <= 2:
            return []
        cands = self._uniq([d for d in self.by_name.get(name, []) if d.kind == "method"])
        if not cands:
            return []
        if len(cands) > MAX_CANDIDATES:
            self.st["calls_too_ambiguous"] += 1
            return []
        self._how = "name" if len(cands) == 1 else "candidate"
        return cands

    def _recv_type(self, recv, cf: CFile, decl: Decl | None) -> tuple[str | None, str]:
        if recv is None:
            return None, "implicit"
        if recv.type == "this_expression" or (recv.type == "identifier" and self.t(recv) == "this"):
            tc = self.classes.get(decl.cls) if decl is not None and decl.cls else None
            return (tc.name, "this") if tc is not None else (None, "this")
        if recv.type == "base_expression" or (recv.type == "identifier" and self.t(recv) == "base"):
            tc = self.classes.get(decl.cls) if decl is not None and decl.cls else None
            return (tc.supers[0], "base") if tc is not None and tc.supers else (None, "base")
        if recv.type == "identifier":
            name = self.t(recv)
            if decl is not None and name in decl.types:
                return decl.types[name], "local"
            tc = self.classes.get(decl.cls) if decl is not None and decl.cls else None
            if tc is not None:
                ft = self.props.get(tc.fqn, {}).get(name) or self._inherited_prop(tc, name)
                if ft:
                    return ft, "field"
            if name[:1].isupper() or self._class_of(name, cf, decl) is not None:
                return name, "type"
            return None, "name"
        if recv.type == "member_access_expression":
            kids = [c for c in recv.children if c.type != "."]
            if not kids:
                return None, "expr"
            field_name = self.t(kids[-1]) if kids[-1].type == "identifier" else None
            obj = kids[0]
            ty, _how = self._recv_type(obj, cf, decl)
            if ty and field_name:
                tc = self._class_of_type(ty, cf, decl)
                ft = (self.props.get(tc.fqn, {}).get(field_name) if tc is not None else None)
                return (ft, "field") if ft else (None, "field")
            text = self.t(recv)
            last = text.rsplit(".", 1)[-1]
            if "." in text and last[:1].isupper():
                return text, "type"
            return None, "expr"
        if recv.type == "invocation_expression":
            name, inner = self._call_parts(recv)
            if not name:
                return None, "expr"
            targets = self._targets(name, inner, cf, decl)
            rets = list(dict.fromkeys(t.ret for t in targets if t.ret))
            if len(rets) == 1:
                return rets[0], "chain"
            return None, "expr"
        if recv.type == "object_creation_expression":
            ty = self._created_type(recv)
            return (ty, "chain") if ty else (None, "expr")
        return None, "expr"

    def _inherited_prop(self, cls: Decl, name: str, depth: int = 0) -> str | None:
        if depth > 8:
            return None
        hit = self.props.get(cls.fqn, {}).get(name)
        if hit:
            return hit
        cf = self._cf.get(cls.file)
        if cf is None:
            return None
        for s in cls.supers:
            sc = self._class_of_type(s, cf, cls)
            if sc is not None:
                r = self._inherited_prop(sc, name, depth + 1)
                if r:
                    return r
        return None

    def _enclosing(self, decl: Decl | None) -> list[Decl]:
        out, seen = [], set()
        c = self.classes.get(decl.cls) if decl is not None and decl.cls else None
        if decl is not None and decl.kind == "class":
            out.append(decl)
            seen.add(decl.fqn)
            c = self.classes.get(decl.cls) if decl.cls else None
        while c is not None and c.fqn not in seen:
            seen.add(c.fqn)
            out.append(c)
            c = self.classes.get(c.cls) if c.cls else None
        return out

    def _class_of(self, short: str, cf: CFile, decl: Decl | None = None) -> Decl | None:
        short = short.split("<", 1)[0]
        for tc in self._enclosing(decl):
            nest = f"{tc.fqn}.{short}"
            if nest in self.classes:
                return self.classes[nest]
        if short in cf.aliases:
            return self._class_of_type(cf.aliases[short], cf, decl)
        ns = (decl.ns if decl is not None else None) or cf.namespace
        if ns and f"{ns}.{short}" in self.classes:
            return self.classes[f"{ns}.{short}"]
        hits = [self.classes[f"{u}.{short}"] for u in cf.usings if f"{u}.{short}" in self.classes]
        if len(hits) == 1:
            return hits[0]
        cands = self.class_short.get(short) or []
        return cands[0] if len(cands) == 1 else None

    def _class_of_type(self, text: str, cf: CFile, decl: Decl | None) -> Decl | None:
        text = text.split("<", 1)[0].strip().rstrip("?")
        if text in self.classes:
            return self.classes[text]
        return self._class_of(text.split(".")[-1], cf, decl)

    def _member(self, cls: Decl | None, name: str, depth: int = 0) -> list[Decl]:
        if cls is None or depth > 8:
            return []
        hit = self.members.get(cls.fqn, {}).get(name)
        if hit:
            return hit
        cf = self._cf.get(cls.file)
        if cf is None:
            return []
        for s in cls.supers:
            sc = self._class_of_type(s, cf, cls)
            if sc is not None and sc is not cls:
                r = self._member(sc, name, depth + 1)
                if r:
                    return r
        return []

    def _uniq(self, ds: list[Decl]) -> list[Decl]:
        seen, out = set(), []
        for d in ds:
            if d.id not in seen:
                seen.add(d.id)
                out.append(d)
        return out

    def _name(self, n) -> str | None:
        ids = [c for c in n.children if c.type == "identifier"]
        if n.type in ("method_declaration",):
            return self.t(ids[-1]) if ids else None
        if n.type == "constructor_declaration":
            return self.t(ids[0]) if ids else None
        if ids:
            return self.t(ids[0] if n.type != "variable_declarator" else ids[0])
        ident = next((c for c in n.children if c.type == "identifier"), None)
        return self.t(ident) if ident is not None else None

    def _return_type(self, n) -> str | None:
        for c in n.children:
            if c.type in ("identifier", "qualified_name", "generic_name", "predefined_type",
                          "nullable_type", "array_type"):
                # method_declaration: return type then name; skip the method name identifier
                if n.type == "method_declaration":
                    ids = [x for x in n.children if x.type == "identifier"]
                    if c.type == "identifier" and ids and c == ids[-1]:
                        continue
                return self.t(c).split("<", 1)[0]
            if c.type == "property_declaration":
                break
        if n.type == "property_declaration":
            for c in n.children:
                if c.type in ("identifier", "qualified_name", "generic_name", "predefined_type",
                              "nullable_type"):
                    ids = [x for x in n.children if x.type == "identifier"]
                    if c.type == "identifier" and ids and c == ids[-1]:
                        continue
                    return self.t(c).split("<", 1)[0]
        return None

    def _params(self, params) -> dict:
        out = {}
        if params is None:
            return out
        for p in params.children:
            if p.type != "parameter":
                continue
            ids = [c for c in p.children if c.type == "identifier"]
            ty = next((c for c in p.children if c.type in (
                "identifier", "qualified_name", "generic_name", "predefined_type", "nullable_type",
                "array_type")), None)
            if ids and ty is not None:
                # last identifier is the parameter name; type may also be identifier
                name = self.t(ids[-1])
                ttext = self.t(ty) if ty != ids[-1] else (self.t(ids[0]) if len(ids) > 1 else None)
                if ttext:
                    out[name] = ttext.split("<", 1)[0]
        return out

    def _locals_into(self, n, types: dict) -> None:
        for c in walk(n):
            if c.type != "variable_declaration":
                continue
            ty_n = next((x for x in c.children if x.type in (
                "identifier", "qualified_name", "generic_name", "predefined_type", "nullable_type",
                "implicit_type")), None)
            ty = self.t(ty_n) if ty_n is not None and ty_n.type != "implicit_type" else None
            for d in c.children:
                if d.type != "variable_declarator":
                    continue
                nm = self._name(d)
                if not nm:
                    continue
                if ty:
                    types[nm] = ty.split("<", 1)[0]
                else:
                    init = next((x for x in d.children if x.type == "object_creation_expression"), None)
                    if init is not None:
                        created = self._created_type(init)
                        if created:
                            types[nm] = created

    def _annotations(self, n) -> tuple[list, set]:
        anns, mods = [], set()
        for c in n.children:
            if c.type == "modifier":
                mods.add(self.t(c))
            elif c.type == "attribute_list":
                for a in c.children:
                    if a.type != "attribute":
                        continue
                    raw = self.t(a)
                    ident = next((x for x in a.children if x.type in ("identifier", "qualified_name")), None)
                    name = self.t(ident).split(".")[-1] if ident is not None else raw.split("(")[0]
                    arg = None
                    args = next((x for x in a.children if x.type == "attribute_argument_list"), None)
                    if args is not None:
                        lit = next((x for x in walk(args) if x.type == "string_literal_content"), None)
                        if lit is not None:
                            arg = self.t(lit)
                    anns.append((name, arg, raw))
        return anns, mods

    def _supers(self, n) -> list[str]:
        base = next((c for c in n.children if c.type == "base_list"), None)
        if base is None:
            return []
        out = []
        for c in base.children:
            if c.type in ("identifier", "qualified_name", "generic_name"):
                out.append(self.t(c).split("<", 1)[0])
        return out
