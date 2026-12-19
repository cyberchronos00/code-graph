"""Go language plugin (heuristic tree-sitter layer, optional scip-go exact mode).

Declarations use import-path ids so the exact layer can map scip-go symbols onto them:

    package:example.com/mod/pkg
    class:example.com/mod/pkg.Type          struct, interface, defined type, alias
    function:example.com/mod/pkg.Func
    method:example.com/mod/pkg.Type.Method
    field:example.com/mod/pkg.Type.Field
    constant:example.com/mod/pkg.C
    variable:example.com/mod/pkg.V
    file:go:<repo-relative path>

Calls are CALLS edges labelled heuristic. Resolution uses the import alias (including
aliased and dot imports), the receiver type, local inference (`x := NewX()`, `x := &X{}`,
`var x X`, parameter and field types), then the same package / module name. Implicit
interfaces emit heuristic IMPLEMENTED_BY edges when a type's method set, including
methods promoted from embedded structs, covers every method of an interface in the module.

`func main` in `package main` and `func init` are entry points. Filename suffixes
(`_linux.go`, `_amd64.go`, `_unix.go`, ...) and `//go:build` / `// +build` lines feed
platform conditions. Exact mode (`CG_GO_SCIP`, default on when `go` and `scip-go` are
installed) maps compiler symbols onto these ids.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ...core.fsutil import keep_file
from ...core.jobs import map_ordered
from ...core.model import EXACT, HEURISTIC
from ...core.paths import rules as path_rules
from ...core.plugin import GraphBuilder, LanguagePlugin, Project
from ...core.syntax_errors import merge, tree_spans
from ..native.ts import TreeSitterMissing
from .modules import find_go_mods, import_alias, package_of

EXTS = (".go",)
MAX_CANDIDATES = 5
GOOS_TAGS = ("linux", "darwin", "windows", "android", "ios", "freebsd", "unix")
GOARCH_TAGS = ("amd64", "arm64", "386", "arm", "wasm")
FILE_SUFFIX = re.compile(
    r"_(linux|darwin|windows|android|ios|freebsd|unix|amd64|arm64|386|arm|wasm)"
    r"(?:_(amd64|arm64|386|arm|wasm))?$"
)
BUILD_LINE = re.compile(r"^//(?:go:build|\s*\+build)\s+(.+)$")
PACKAGE_LINE = re.compile(r"(?m)^[ \t]*package[ \t]+(\w+)")


def parser():
    try:
        from tree_sitter import Language, Parser
        import tree_sitter_go as m
    except ImportError as e:  # pragma: no cover
        raise TreeSitterMissing(
            f"tree-sitter grammar for go not installed ({e}); pip install tree-sitter tree-sitter-go") from e
    return Parser(Language(m.language()))


_GO_TLS = threading.local()


def _thread_parser():
    p = getattr(_GO_TLS, "parser", None)
    if p is None:
        _GO_TLS.parser = p = parser()
    return p


def _as_utf8(raw: bytes) -> tuple[bytes, bool]:
    try:
        raw.decode("utf-8")
        return raw, True
    except UnicodeDecodeError:
        return raw.decode("latin-1").encode("utf-8"), False


def _parse_go_file(payload: tuple) -> dict:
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
    return {"rel": rel, "kind": "ok", "src": src, "utf8": utf8, "tree": tree, "err": err}


def source_files(root: Path, project=None) -> list[str]:
    rules = path_rules(project, "go")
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


@dataclass
class Decl:
    id: str
    kind: str
    name: str
    fqn: str
    file: str
    line: int
    end: int
    pkg: str
    recv: str | None = None          # receiver type name (no pointer)
    ptr_recv: bool = False
    ret: str | None = None
    types: dict = field(default_factory=dict)
    go_kind: str | None = None       # struct | interface | alias | defined
    embedded: list = field(default_factory=list)


class GFile:
    def __init__(self, rel: str, src: bytes, tree, pkg_path: str):
        self.rel, self.src, self.tree, self.pkg_path = rel, src, tree, pkg_path
        self.package = ""
        self.imports: dict[str, str] = {}     # alias -> import path
        self.dots: list[str] = []
        self.locals: dict[str, dict[str, str]] = defaultdict(dict)  # owner id -> name -> type
        self.test = rel.endswith("_test.go")


class GoPlugin(LanguagePlugin):
    name = "go"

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
        self.modules = find_go_mods(self.root)
        self.decls: dict[str, Decl] = {}
        self.by_name: dict[str, list[Decl]] = defaultdict(list)
        self.types: dict[str, Decl] = {}
        self.methods: dict[str, dict[str, list[Decl]]] = defaultdict(lambda: defaultdict(list))
        self.fields: dict[str, dict[str, str]] = defaultdict(dict)
        self.embeds: dict[str, list[str]] = defaultdict(list)
        self.funcs: dict[str, dict[str, Decl]] = defaultdict(dict)
        self.calls: list[tuple] = []
        self.bodies: list[Decl] = []
        self.st: dict = defaultdict(int)
        gfiles, failed, errs = [], [], {}
        t_parse = time.perf_counter()
        root_s = str(self.root)
        parsed = map_ordered(_parse_go_file, [(root_s, rel) for rel in files], processes=False)
        parse_s = time.perf_counter() - t_parse
        for rec in parsed:
            rel = rec["rel"]
            if rec["kind"] != "ok":
                failed.append(rel)
                continue
            if not rec["utf8"]:
                self.st["non_utf8_files"] += 1
            if rec["err"] is not None:
                self.st["files_with_syntax_errors"] += 1
                errs[rel] = rec["err"]
            pkg_path = package_of(rel, self.modules)
            gf = GFile(rel, rec["src"], rec["tree"], pkg_path)
            gfiles.append(gf)
        self._gf = {gf.rel: gf for gf in gfiles}
        for gf in gfiles:
            self.cur = gf
            self._header(gf)
            self._file_node(gf)
            self._platform(gf)
        for gf in gfiles:
            self.cur = gf
            self._type_decls(gf)
        for gf in gfiles:
            self.cur = gf
            self._func_decls(gf)
        for gf in gfiles:
            self.cur = gf
            self._collect_refs(gf)
        self._resolve_calls()
        self._interfaces()
        self._mark_tests()
        self.file_report = {"seen": [gf.rel for gf in gfiles] + failed, "parse_failed": failed, "syntax_errors": errs}
        mode = self._exact(project, files)
        self.program = self
        st = dict(self.st)
        st.update({"mode": mode, "files": len(gfiles), "declarations": len(self.decls),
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
                    info["status"] = info.get("status") or "the SCIP index has no Go documents"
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

    def _test_attrs(self, gf: GFile, extra: dict | None = None) -> dict:
        attrs = dict(extra or {})
        if gf.test:
            attrs["test"] = True
        return attrs

    def _file_node(self, gf: GFile) -> str:
        fid = self.b.add_node("file", f"go:{gf.rel}", name=gf.rel, file=gf.rel, line=1, lang="go",
                              module=gf.pkg_path or None, attrs=self._test_attrs(gf) or None)
        if gf.pkg_path:
            pid = self.b.add_node("package", gf.pkg_path, name=gf.package or gf.pkg_path.rsplit("/", 1)[-1],
                                  fqn=gf.pkg_path, file=gf.rel, line=1, lang="go", module=gf.pkg_path)
            self.b.add_edge(fid, pid, "CONTAINS", gf.rel, 1, EXACT)
        return fid

    def _header(self, gf: GFile) -> None:
        text = gf.src.decode("utf-8", "replace")
        m = PACKAGE_LINE.search(text)
        gf.package = m.group(1) if m else Path(gf.rel).parent.name or "main"
        for n in gf.tree.root_node.children:
            if n.type != "import_declaration":
                continue
            specs = []
            for c in n.children:
                if c.type == "import_spec":
                    specs.append(c)
                elif c.type == "import_spec_list":
                    specs.extend(x for x in c.children if x.type == "import_spec")
            for spec in specs:
                path_n = next((x for x in spec.children if x.type == "interpreted_string_literal"), None)
                if path_n is None:
                    continue
                path = self.t(path_n).strip('"')
                names = [x for x in spec.children if x.type in ("package_identifier", "dot", "blank_identifier")]
                if names and names[0].type == "blank_identifier":
                    continue
                if names and names[0].type == "dot":
                    gf.dots.append(path)
                    continue
                alias = self.t(names[0]) if names else import_alias(path)
                gf.imports[alias] = path

    def _add(self, d: Decl) -> Decl:
        self.decls[d.id] = d
        self.by_name[d.name].append(d)
        return d

    def _type_decls(self, gf: GFile) -> None:
        for n in gf.tree.root_node.children:
            if n.type == "type_declaration":
                for spec in n.children:
                    if spec.type in ("type_spec", "type_alias"):
                        self._type_spec(spec, gf)
            elif n.type in ("const_declaration", "var_declaration"):
                kind = "constant" if n.type == "const_declaration" else "variable"
                for spec in n.children:
                    if spec.type in ("const_spec", "var_spec"):
                        self._value_spec(spec, gf, kind)

    def _func_decls(self, gf: GFile) -> None:
        for n in gf.tree.root_node.children:
            if n.type == "function_declaration":
                self._func(n, gf, None)
            elif n.type == "method_declaration":
                self._func(n, gf, self._receiver(n))

    def _receiver(self, n) -> tuple[str, bool] | None:
        recv = next((c for c in n.children if c.type == "parameter_list"), None)
        if recv is None:
            return None
        ptr = False
        name = None
        for c in recv.children:
            if c.type != "parameter_declaration":
                continue
            for x in c.children:
                if x.type == "pointer_type":
                    ptr = True
                    inner = next((y for y in x.children if y.type in ("type_identifier", "generic_type")), None)
                    name = self._type_name(inner) if inner is not None else self._type_name(x)
                elif x.type in ("type_identifier", "generic_type"):
                    name = self._type_name(x)
        return (name, ptr) if name else None

    def _type_name(self, n) -> str | None:
        if n is None:
            return None
        if n.type == "type_identifier":
            return self.t(n)
        if n.type == "pointer_type":
            inner = next((c for c in n.children if c.is_named), None)
            return self._type_name(inner)
        if n.type == "generic_type":
            base = next((c for c in n.children if c.type != "type_arguments"), None)
            return self._type_name(base)
        if n.type == "qualified_type":
            return self.t(n)
        if n.type == "slice_type" or n.type == "array_type":
            inner = next((c for c in n.children if c.type in ("type_identifier", "qualified_type", "pointer_type")), None)
            return self._type_name(inner)
        return None

    def _result_type(self, n) -> str | None:
        kids = list(n.children)
        # result is the last type-like child before the block
        block_i = next((i for i, c in enumerate(kids) if c.type == "block"), len(kids))
        for c in reversed(kids[:block_i]):
            if c.type == "parameter_list":
                # function vs method: method has two parameter lists; the second is params, result may follow
                continue
            if c.type in ("type_identifier", "pointer_type", "qualified_type", "generic_type",
                          "slice_type", "array_type", "map_type"):
                return self._type_name(c) or self.t(c)
        return None

    def _params(self, n) -> dict[str, str]:
        out = {}
        lists = [c for c in n.children if c.type == "parameter_list"]
        # method: first list is receiver
        params = lists[-1] if lists else None
        if params is None:
            return out
        for p in params.children:
            if p.type != "parameter_declaration":
                continue
            ty = None
            names = []
            for c in p.children:
                if c.type == "identifier":
                    names.append(self.t(c))
                elif c.is_named and c.type not in ("identifier",):
                    ty = self._type_name(c) or self.t(c)
            if ty:
                for nm in names:
                    out[nm] = ty.lstrip("*")
        return out

    def _func(self, n, gf: GFile, recv: tuple[str, bool] | None) -> None:
        if recv:
            name_n = next((c for c in n.children if c.type == "field_identifier"), None)
        else:
            name_n = next((c for c in n.children if c.type == "identifier"), None)
        if name_n is None:
            return
        name = self.t(name_n)
        line, end = n.start_point[0] + 1, n.end_point[0] + 1
        pkg = gf.pkg_path
        if recv:
            rname, ptr = recv
            fid = f"method:{pkg}.{rname}.{name}"
            d = Decl(fid, "method", name, f"{pkg}.{rname}.{name}", gf.rel, line, end, pkg,
                     recv=rname, ptr_recv=ptr, ret=self._result_type(n), types=self._params(n))
            self.methods[f"{pkg}.{rname}"][name].append(d)
        else:
            fid = f"function:{pkg}.{name}"
            d = Decl(fid, "function", name, f"{pkg}.{name}", gf.rel, line, end, pkg,
                     ret=self._result_type(n), types=self._params(n))
            self.funcs[pkg][name] = d
        self._add(d)
        self.bodies.append(d)
        entry = None
        if d.kind == "function" and name == "main" and gf.package == "main":
            entry = "main"
        elif d.kind == "function" and name == "init":
            entry = "main"
        attrs = {"go_kind": "method" if recv else "function"}
        if recv:
            attrs["receiver"] = ("*" if recv[1] else "") + recv[0]
        self.b.add_node(d.kind, d.fqn, name=name, fqn=d.fqn, file=gf.rel, line=line, end_line=end,
                        lang="go", module=pkg, attrs=self._test_attrs(gf, attrs), entry_kind=entry)
        if pkg:
            self.b.add_edge(f"package:{pkg}", d.id, "CONTAINS", gf.rel, line, EXACT)
        if recv:
            self.b.add_edge(f"class:{pkg}.{recv[0]}", d.id, "CONTAINS", gf.rel, line, EXACT)

    def _type_spec(self, spec, gf: GFile) -> None:
        name_n = next((c for c in spec.children if c.type == "type_identifier"), None)
        if name_n is None:
            return
        name = self.t(name_n)
        body = next((c for c in spec.children if c.type in ("struct_type", "interface_type")), None)
        alias = spec.type == "type_alias"
        go_kind = "alias" if alias else (
            "struct" if body is not None and body.type == "struct_type" else
            "interface" if body is not None and body.type == "interface_type" else "defined")
        pkg = gf.pkg_path
        line, end = spec.start_point[0] + 1, spec.end_point[0] + 1
        d = Decl(f"class:{pkg}.{name}", "class", name, f"{pkg}.{name}", gf.rel, line, end, pkg, go_kind=go_kind)
        self._add(d)
        self.types[d.fqn] = d
        self.b.add_node("class", d.fqn, name=name, fqn=d.fqn, file=gf.rel, line=line, end_line=end,
                        lang="go", module=pkg, attrs=self._test_attrs(gf, {"go_kind": go_kind}))
        if pkg:
            self.b.add_edge(f"package:{pkg}", d.id, "CONTAINS", gf.rel, line, EXACT)
        if body is None:
            return
        if body.type == "struct_type":
            fl = next((c for c in body.children if c.type == "field_declaration_list"), None)
            if fl is None:
                return
            for fd in fl.children:
                if fd.type != "field_declaration":
                    continue
                self._struct_field(fd, d, gf)
        elif body.type == "interface_type":
            for ch in body.children:
                if ch.type == "method_elem":
                    mn = next((c for c in ch.children if c.type == "field_identifier"), None)
                    if mn is None:
                        continue
                    mname = self.t(mn)
                    md = Decl(f"method:{pkg}.{name}.{mname}", "method", mname, f"{pkg}.{name}.{mname}",
                              gf.rel, ch.start_point[0] + 1, ch.end_point[0] + 1, pkg, recv=name)
                    self._add(md)
                    self.methods[d.fqn][mname].append(md)
                    self.b.add_node("method", md.fqn, name=mname, fqn=md.fqn, file=gf.rel, line=md.line,
                                    end_line=md.end, lang="go", module=pkg,
                                    attrs=self._test_attrs(gf, {"go_kind": "interface_method"}))
                    self.b.add_edge(d.id, md.id, "CONTAINS", gf.rel, md.line, EXACT)
                elif ch.type in ("type_identifier", "qualified_type", "type_elem"):
                    # embedded interface
                    tname = self._type_name(ch) or self.t(ch)
                    self.embeds[d.fqn].append(tname)
                    d.embedded.append(tname)

    def _struct_field(self, fd, owner: Decl, gf: GFile) -> None:
        names = [c for c in fd.children if c.type == "field_identifier"]
        ty_n = next((c for c in fd.children if c.type not in ("field_identifier", "comment") and c.is_named
                     and c.type != "raw_string_literal" and c.type != "interpreted_string_literal"), None)
        ty = (self._type_name(ty_n) or (self.t(ty_n) if ty_n is not None else "")) if ty_n is not None else ""
        ty_clean = ty.lstrip("*")
        embedded = not names
        if embedded:
            short = ty_clean.rsplit(".", 1)[-1]
            names_s = [short]
        else:
            names_s = [self.t(n) for n in names]
        for nm in names_s:
            fid = f"field:{owner.fqn}.{nm}"
            self.fields[owner.fqn][nm] = ty_clean
            if embedded:
                self.embeds[owner.fqn].append(ty_clean)
                owner.embedded.append(ty_clean)
            self.b.add_node("field", f"{owner.fqn}.{nm}", name=nm, fqn=f"{owner.fqn}.{nm}",
                            file=gf.rel, line=fd.start_point[0] + 1, lang="go", module=owner.pkg,
                            attrs=self._test_attrs(gf, {"embedded": True} if embedded else {}))
            self.b.add_edge(owner.id, fid, "CONTAINS", gf.rel, fd.start_point[0] + 1, EXACT)

    def _value_spec(self, spec, gf: GFile, kind: str) -> None:
        pkg = gf.pkg_path
        for c in spec.children:
            if c.type != "identifier":
                continue
            name = self.t(c)
            if name == "_":
                continue
            nid_key = f"{pkg}.{name}"
            d = Decl(f"{kind}:{nid_key}", kind, name, nid_key, gf.rel, spec.start_point[0] + 1,
                     spec.end_point[0] + 1, pkg)
            self._add(d)
            self.b.add_node(kind, nid_key, name=name, fqn=nid_key, file=gf.rel, line=d.line,
                            lang="go", module=pkg, attrs=self._test_attrs(gf) or None)
            if pkg:
                self.b.add_edge(f"package:{pkg}", d.id, "CONTAINS", gf.rel, d.line, EXACT)

    def _platform(self, gf: GFile) -> None:
        from ...platforms import Cond, mark
        text = gf.src.decode("utf-8", "replace")
        lines = text.splitlines()
        last = max(len(lines), 1)
        stem = Path(gf.rel).name[:-3] if gf.rel.endswith(".go") else Path(gf.rel).stem
        m = FILE_SUFFIX.search(stem)
        atoms = []
        if m:
            a, b = m.group(1), m.group(2)
            atoms.append(self._tag_atom(a))
            if b:
                atoms.append(self._tag_atom(b))
        # build constraints must appear before the package clause
        pkg_at = next((i for i, ln in enumerate(lines) if ln.startswith("package ")), len(lines))
        build_expr = None
        plus = []
        for ln in lines[:pkg_at]:
            bm = BUILD_LINE.match(ln.strip())
            if not bm:
                continue
            raw = bm.group(1).strip()
            if ln.strip().startswith("//go:build"):
                build_expr = raw
            else:
                plus.append(raw)
        if build_expr:
            tree = self._parse_build(build_expr)
            if tree:
                mark(self.b, gf.rel, 1, last, Cond("tree", tree, f"//go:build {build_expr}"))
                self.st["platform_blocks"] += 1
        elif plus:
            # legacy: space = AND within a line, multiple lines = OR; comma = OR, space = AND on one line
            or_parts = []
            for raw in plus:
                and_line = []
                for or_group in raw.split():
                    opts = [self._tag_atom(x) for x in or_group.split(",") if x]
                    opts = [x for x in opts if x]
                    if len(opts) == 1:
                        and_line.append(opts[0])
                    elif opts:
                        and_line.append(("any", opts))
                if len(and_line) == 1:
                    or_parts.append(and_line[0])
                elif and_line:
                    or_parts.append(("all", and_line))
            tree = or_parts[0] if len(or_parts) == 1 else (("any", or_parts) if or_parts else None)
            if tree:
                mark(self.b, gf.rel, 1, last, Cond("tree", tree, "// +build " + " ".join(plus)))
                self.st["platform_blocks"] += 1
        if atoms:
            tree = atoms[0] if len(atoms) == 1 else ("all", atoms)
            mark(self.b, gf.rel, 1, last, Cond("tree", tree, Path(gf.rel).name))
            self.st["platform_files"] += 1

    def _tag_atom(self, tag: str):
        tag = tag.lstrip("!")
        neg = False
        if tag.startswith("!"):
            neg = True
            tag = tag[1:]
        if tag == "unix":
            atom = ("atom", "unix", None)
        elif tag in ("linux", "windows", "android", "ios"):
            atom = ("atom", "platform", tag)
        elif tag == "darwin":
            atom = ("atom", "platform", "macos")
        elif tag in GOARCH_TAGS:
            atom = ("atom", "target_arch", tag)
        else:
            atom = ("atom", "platform", tag)
        return ("not", atom) if neg else atom

    def _parse_build(self, expr: str):
        """Parse a //go:build expression into a platforms Cond tree. Unknown tags stay as platform atoms."""
        tokens = re.findall(r"&&|\|\||!|\(|\)|[A-Za-z0-9_.]+", expr)
        i = 0

        def peek():
            return tokens[i] if i < len(tokens) else None

        def eat(tok=None):
            nonlocal i
            if i >= len(tokens):
                return None
            if tok is not None and tokens[i] != tok:
                return None
            t = tokens[i]
            i += 1
            return t

        def parse_or():
            left = parse_and()
            parts = [left] if left else []
            while peek() == "||":
                eat("||")
                parts.append(parse_and())
            parts = [p for p in parts if p]
            if not parts:
                return None
            return parts[0] if len(parts) == 1 else ("any", parts)

        def parse_and():
            left = parse_unary()
            parts = [left] if left else []
            while peek() == "&&":
                eat("&&")
                parts.append(parse_unary())
            parts = [p for p in parts if p]
            if not parts:
                return None
            return parts[0] if len(parts) == 1 else ("all", parts)

        def parse_unary():
            if peek() == "!":
                eat("!")
                inner = parse_unary()
                return ("not", inner) if inner else None
            if peek() == "(":
                eat("(")
                inner = parse_or()
                eat(")")
                return inner
            tok = eat()
            if not tok or tok in ("&&", "||", ")"):
                return None
            return self._tag_atom(tok)

        return parse_or()

    def _collect_refs(self, gf: GFile) -> None:
        fid = f"file:go:{gf.rel}"
        for d in self.bodies:
            if d.file != gf.rel:
                continue
            node = self._decl_node(gf, d)
            if node is None:
                continue
            body = next((c for c in node.children if c.type == "block"), None)
            if body is None:
                continue
            self._infer_locals(body, d, gf)
            self._walk_calls(body, d, gf)
        # file-level: nothing else
        _ = fid

    def _decl_node(self, gf: GFile, d: Decl):
        want = "method_declaration" if d.kind == "method" else "function_declaration"
        stack = [gf.tree.root_node]
        while stack:
            n = stack.pop()
            if n.type == want and n.start_point[0] + 1 == d.line:
                return n
            stack.extend(n.children)
        return None

    def _infer_locals(self, body, decl: Decl, gf: GFile) -> None:
        env = gf.locals[decl.id]
        env.update(decl.types)
        if decl.recv:
            env[self._recv_name(gf, decl)] = decl.recv
        stack = [body]
        while stack:
            n = stack.pop()
            if n.type == "short_var_declaration":
                left = next((c for c in n.children if c.type == "expression_list"), None)
                right = None
                seen_assign = False
                for c in n.children:
                    if c.type == ":=":
                        seen_assign = True
                        continue
                    if seen_assign and c.type == "expression_list":
                        right = c
                if left is not None and right is not None:
                    names = [self.t(x) for x in left.children if x.type == "identifier"]
                    vals = [x for x in right.children if x.is_named]
                    for nm, val in zip(names, vals):
                        ty = self._expr_type(val, decl, gf)
                        if ty:
                            env[nm] = ty
            elif n.type == "var_spec":
                ty_n = next((c for c in n.children if c.type in (
                    "type_identifier", "pointer_type", "qualified_type", "generic_type")), None)
                ty = self._type_name(ty_n) if ty_n is not None else None
                names = [self.t(c) for c in n.children if c.type == "identifier"]
                if ty:
                    for nm in names:
                        env[nm] = ty.lstrip("*")
                else:
                    val = next((c for c in n.children if c.type == "expression_list"), None)
                    if val is not None:
                        vals = [x for x in val.children if x.is_named]
                        for nm, v in zip(names, vals):
                            et = self._expr_type(v, decl, gf)
                            if et:
                                env[nm] = et
            stack.extend(reversed(n.children))

    def _recv_name(self, gf: GFile, decl: Decl) -> str:
        node = self._decl_node(gf, decl)
        if node is None:
            return "recv"
        recv = next((c for c in node.children if c.type == "parameter_list"), None)
        if recv is None:
            return "recv"
        for p in recv.children:
            if p.type == "parameter_declaration":
                ident = next((c for c in p.children if c.type == "identifier"), None)
                if ident is not None:
                    return self.t(ident)
        return "recv"

    def _expr_type(self, n, decl: Decl, gf: GFile) -> str | None:
        if n is None:
            return None
        if n.type == "unary_expression":
            inner = next((c for c in n.children if c.is_named), None)
            return self._expr_type(inner, decl, gf)
        if n.type == "composite_literal":
            ty = next((c for c in n.children if c.type in ("type_identifier", "qualified_type", "generic_type")), None)
            return (self._type_name(ty) or "").lstrip("*") or None
        if n.type == "call_expression":
            fn = n.children[0] if n.children else None
            if fn is None:
                return None
            if fn.type == "identifier":
                d = self.funcs.get(gf.pkg_path, {}).get(self.t(fn))
                return (d.ret or "").lstrip("*") or None if d else None
            if fn.type == "selector_expression":
                recv, name = self._sel(fn)
                pkg = gf.imports.get(recv or "")
                if pkg:
                    d = self.funcs.get(pkg, {}).get(name or "")
                    if d and d.ret:
                        return d.ret.lstrip("*")
                ty = gf.locals[decl.id].get(recv or "")
                if ty:
                    ms = self.methods.get(self._qualify(ty, gf), {}).get(name or "", [])
                    if ms and ms[0].ret:
                        return ms[0].ret.lstrip("*")
        if n.type == "identifier":
            return gf.locals[decl.id].get(self.t(n))
        return None

    def _sel(self, n) -> tuple[str | None, str | None]:
        recv_n = n.children[0] if n.children else None
        name_n = next((c for c in reversed(n.children) if c.type == "field_identifier"), None)
        recv = self.t(recv_n) if recv_n is not None else None
        name = self.t(name_n) if name_n is not None else None
        return recv, name

    def _walk_calls(self, body, decl: Decl, gf: GFile) -> None:
        stack = [body]
        while stack:
            n = stack.pop()
            if n.type == "call_expression":
                fn = n.children[0] if n.children else None
                line = n.start_point[0] + 1
                if fn is not None and fn.type == "identifier":
                    self.calls.append((decl.id, self.t(fn), None, line, gf, decl))
                elif fn is not None and fn.type == "selector_expression":
                    recv, name = self._sel(fn)
                    if name:
                        self.calls.append((decl.id, name, recv, line, gf, decl))
            stack.extend(reversed(n.children))

    def _qualify(self, ty: str, gf: GFile) -> str:
        ty = ty.lstrip("*")
        if "." in ty:
            alias, name = ty.split(".", 1)
            pkg = gf.imports.get(alias)
            if pkg:
                return f"{pkg}.{name}"
        if f"{gf.pkg_path}.{ty}" in self.types:
            return f"{gf.pkg_path}.{ty}"
        hits = [fq for fq in self.types if fq.endswith("." + ty)]
        return hits[0] if len(hits) == 1 else f"{gf.pkg_path}.{ty}"

    def _resolve_calls(self) -> None:
        for owner, name, recv, line, gf, decl in self.calls:
            self.cur = gf
            targets = self._targets(name, recv, gf, decl)
            if not targets:
                self.st["calls_unresolved"] += 1
                continue
            how = {}
            if len(targets) > 1:
                how = {"binding": "candidate", "candidates": len(targets)}
                self.st["call_candidate_edges"] += len(targets)
            for t in targets[:MAX_CANDIDATES]:
                self.b.add_edge(owner, t.id, "CALLS", gf.rel, line, HEURISTIC, **how)
            self.st["calls_resolved"] += 1

    def _targets(self, name: str, recv: str | None, gf: GFile, decl: Decl) -> list[Decl]:
        if recv is None:
            fn = self.funcs.get(gf.pkg_path, {}).get(name)
            if fn:
                return [fn]
            for path in gf.dots:
                fn = self.funcs.get(path, {}).get(name)
                if fn:
                    return [fn]
            # unique name in the module
            hits = [d for d in self.by_name.get(name, []) if d.kind == "function"]
            return hits[:MAX_CANDIDATES] if 1 <= len(hits) <= MAX_CANDIDATES else []
        # import alias: pkg.Func
        path = gf.imports.get(recv)
        if path:
            fn = self.funcs.get(path, {}).get(name)
            if fn:
                return [fn]
            # method on a type named like the imported package? skip
        # receiver local / param / field
        ty = gf.locals.get(decl.id, {}).get(recv)
        if ty is None and decl.recv and recv == self._recv_name(gf, decl):
            ty = decl.recv
        if ty is None and "." not in recv:
            # field of the receiver: r.field.Method
            if decl.recv:
                ty = self.fields.get(f"{decl.pkg}.{decl.recv}", {}).get(recv)
        if ty:
            q = self._qualify(ty, gf)
            ms = list(self.methods.get(q, {}).get(name, []))
            if ms:
                return ms[:1]
            # promoted
            for emb in self._promoted_owners(q):
                ms = list(self.methods.get(emb, {}).get(name, []))
                if ms:
                    return ms[:1]
        # Type.Method via type name
        q = self._qualify(recv, gf)
        ms = list(self.methods.get(q, {}).get(name, []))
        if ms:
            return ms[:1]
        hits = [d for d in self.by_name.get(name, []) if d.kind in ("function", "method")]
        return hits[:MAX_CANDIDATES] if 1 <= len(hits) <= MAX_CANDIDATES else []

    def _promoted_owners(self, type_fqn: str, seen=None) -> list[str]:
        seen = seen or set()
        if type_fqn in seen:
            return []
        seen.add(type_fqn)
        out = []
        gf = None
        d = self.types.get(type_fqn)
        if d:
            gf = self._gf.get(d.file)
        for emb in self.embeds.get(type_fqn, []):
            q = self._qualify(emb, gf) if gf else emb
            out.append(q)
            out.extend(self._promoted_owners(q, seen))
        return out

    def _method_set(self, type_fqn: str) -> set[str]:
        names = set(self.methods.get(type_fqn, {}))
        for owner in self._promoted_owners(type_fqn):
            names |= set(self.methods.get(owner, {}))
        return names

    def _interfaces(self) -> None:
        ifaces = [d for d in self.types.values() if d.go_kind == "interface"]
        concretes = [d for d in self.types.values() if d.go_kind in ("struct", "defined", "alias")]
        for iface in ifaces:
            need = set(self.methods.get(iface.fqn, {}))
            for emb in self._promoted_owners(iface.fqn):
                need |= set(self.methods.get(emb, {}))
            if not need:
                continue
            for conc in concretes:
                if conc.pkg.split("/")[0:3] != iface.pkg.split("/")[0:3] and conc.pkg != iface.pkg:
                    # same module: share the module prefix (first path of go module)
                    if not self._same_module(conc.pkg, iface.pkg):
                        continue
                have = self._method_set(conc.fqn)
                if need <= have:
                    self.b.add_edge(iface.id, conc.id, "IMPLEMENTS", conc.file, conc.line, HEURISTIC)
                    for mname in sorted(need):
                        srcs = self.methods.get(iface.fqn, {}).get(mname) or []
                        dsts = self.methods.get(conc.fqn, {}).get(mname) or []
                        if not dsts:
                            for owner in self._promoted_owners(conc.fqn):
                                dsts = self.methods.get(owner, {}).get(mname) or []
                                if dsts:
                                    break
                        for s in srcs:
                            for t in dsts[:1]:
                                self.b.add_edge(s.id, t.id, "IMPLEMENTED_BY", t.file, t.line, HEURISTIC)
                    self.st["implemented_by"] += 1

    def _same_module(self, a: str, b: str) -> bool:
        mods = list(self.modules.values())
        def mod_of(pkg):
            hits = [m for m in mods if pkg == m or pkg.startswith(m + "/")]
            return max(hits, key=len) if hits else pkg
        return mod_of(a) == mod_of(b)

    def _mark_tests(self) -> None:
        """`TestX(t *testing.T)` in `*_test.go` is a test entry. Helpers in those files stay `attrs.test`."""
        for d in self.decls.values():
            gf = self._gf.get(d.file)
            if gf is None or not gf.test or d.kind not in ("function", "method"):
                continue
            if d.name == "TestMain" or not d.name.startswith("Test") or len(d.name) < 5:
                continue
            if not d.name[4].isupper():
                continue
            if d.kind == "function":
                if not any(v.lstrip("*") in ("T", "testing.T") for v in d.types.values()):
                    continue
            # testify suite methods are `func (s *Suite) TestX()` with no `*testing.T` parameter
            n = self.b.nodes.get(d.id)
            if n is None:
                continue
            n.entry_kind = "test"
            n.attrs["test"] = True
            n.attrs["framework"] = "go test"
            self.st["test_cases"] = self.st.get("test_cases", 0) + 1
