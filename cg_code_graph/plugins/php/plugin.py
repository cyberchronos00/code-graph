"""PHP language plugin.

1. Runs extractor/extract.php (nikic/php-parser + NameResolver) -> per-file JSON facts.
2. Builds symbol tables (classes/interfaces/traits/enums, methods, properties, functions).
3. Flow-insensitive local type inference per function body (params, typed/promoted
   properties, `new`, assignments, @var/@param/@return docblocks, instanceof, closure
   params, inferred return types), iterated to a fixed point across the program.
4. Emits CALLS / IMPLEMENTED_BY / OVERRIDDEN_BY / INSTANTIATES / INJECTS / EXTENDS ...
   Framework plugins (e.g. Laravel) register type rules and fact handlers on the
   PhpProgram before step 3/4, so they can resolve facades, Eloquent builders, etc.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ...core import extractors
from ...core.model import EXACT, HEURISTIC, RESOLVED
from ...core.fsutil import keep_file
from ...core.paths import rel_dir, rules as path_rules
from ...core.plugin import FrameworkPlugin, GraphBuilder, LanguagePlugin, Project
from ...core.jobs import map_shards

EXTRACTOR = Path(__file__).parent / "extractor" / "extract.php"
SCALARS = {"int", "string", "bool", "float", "array", "mixed", "void", "null", "callable", "iterable",
           "object", "false", "true", "never", "resource", "list"}
_TEMPLATE_RE = re.compile(r"@template\s+([A-Za-z_][A-Za-z0-9_]*)")


def php_head(t: str | None) -> str | None:
    """`Box<Engine>` -> `Box`; other types unchanged."""
    if not t:
        return t
    i = t.find("<")
    return t[:i] if i > 0 else t


def php_args(t: str | None) -> list[str]:
    """Top-level generic arguments of `Box<Engine, Foo>`."""
    if not t or "<" not in t or not t.endswith(">"):
        return []
    inner, depth, cur, out = t[t.find("<") + 1:-1], 0, "", []
    for ch in inner + ",":
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            if cur.strip():
                out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return out


def php_templates(doc: str | None, extra: list | None = None) -> list[str]:
    names = list(extra or [])
    if doc:
        names.extend(_TEMPLATE_RE.findall(doc))
    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out
# Heuristic unique-name fallback never applies to these (framework-common names).
HEURISTIC_STOP = set("""handle get set first find all create update delete save make toarray render boot register with
where map filter each count exists value load refresh fresh push pull put send build run execute call apply resolve
validate authorize rules messages up down definition casts fill getkey tojson jsonserialize offsetget format parse process
store show index destroy edit label table form schema query toresponse broadcaston broadcastas broadcastwith via tomail
toarray failed middleware getname getid title description""".split())
# test code: Laravel/PHPUnit/Pest keep tests under tests/ (also Modules/<x>/Tests/ in modular apps)
TEST_PATH_RE = re.compile(r"(^|/)(tests|Tests)/")


def is_test_path(path: str | None) -> bool:
    return bool(path and TEST_PATH_RE.search(path))


def module_of(path: str | None) -> str | None:
    if not path:
        return None
    parts = path.split("/")
    if parts[0] == "app":
        segs = parts[1:-1]
        return "/".join(segs[:3]) if segs else "app"
    if parts[0] == "database":
        return "/".join(parts[:2])
    return parts[0] if len(parts) > 1 else "(root)"


@dataclass
class PhpFunc:
    id: str
    name: str
    cls: str | None
    file: str
    line: int
    end_line: int
    doc: str | None
    params: list
    returns: list
    facts: list
    static: bool = False
    abstract: bool = False
    visibility: str = "public"
    inferred: set = field(default_factory=set)
    env: dict = field(default_factory=dict)
    skel: list = field(default_factory=list)
    returns_nullable: bool = False
    templates: list = field(default_factory=list)   # `@template T` on the method (#232)
    dead: dict = field(default_factory=dict)   # fact index -> guard evidence, per gate scenario (see gating.py)
    attributes: list = field(default_factory=list)   # PHP 8 attribute names on a method (e.g. PHPUnit\Framework\Attributes\Test)
    attribute_args: list = field(default_factory=list)  # [{name, args, named, line}] literal attribute arguments


@dataclass
class PhpClass:
    fqcn: str
    kind: str
    file: str
    line: int
    end_line: int
    doc: str | None
    extends: list
    implements: list
    traits: list
    abstract: bool
    props: dict
    consts: list
    methods: dict  # lower name -> PhpFunc
    cases: list = field(default_factory=list)    # PHP 8.1 enum cases (#84)
    attributes: list = field(default_factory=list)  # PHP 8 attributes on the class, with literal arguments
    cfacts: list = field(default_factory=list)   # class-level constant reads: property defaults, constant / case values, attributes
    templates: list = field(default_factory=list)  # `@template T` on the class (#232)


class ResolveCtx:
    """Per-function resolution context handed to framework fact handlers."""

    def __init__(self, prog: "PhpProgram", fn: PhpFunc):
        self.prog, self.fn = prog, fn
        self.env = fn.env

    def type_of(self, d) -> set:
        return self.prog.type_of(d, self.fn, self.env)

    def strings_of(self, d) -> list[str]:
        """Literal string values an expression can take (str / alternatives)."""
        if not d:
            return []
        if d.get("k") == "str":
            return [d["v"]]
        if d.get("k") == "alt":
            out = []
            for o in d["opts"]:
                out += self.strings_of(o)
            return out
        return []


class PhpProgram:
    def __init__(self, project: Project, records: list[dict], builder: GraphBuilder):
        self.project, self.records, self.b = project, records, builder
        self.classes: dict[str, PhpClass] = {}
        self.lower_classes: dict[str, str] = {}
        self.functions: dict[str, PhpFunc] = {}
        self.scripts: dict[str, PhpFunc] = {}
        self.all_funcs: list[PhpFunc] = []   # application code only
        # test code (tests/): in the symbol tables so tests resolve their calls into the app, but analysed in a
        # separate pass whose edges never feed the application graph (see cg_code_graph/tests_index.py)
        self.test_funcs: list[PhpFunc] = []
        self.test_classes: set[str] = set()
        # framework hooks
        self.static_call_rules: list[Callable] = []
        self.method_call_rules: list[Callable] = []
        self.prop_rules: list[Callable] = []
        self.func_rules: list[Callable] = []
        self.fact_handlers: list[Callable] = []
        self.test_fact_handlers: list[Callable] = []   # handlers run on test code only (HTTP test calls, ...)
        self.stats = defaultdict(int)
        self._load()

    # ---------------- symbol tables ----------------
    def _load(self):
        for rec in self.records:
            f = rec["file"]
            in_test = is_test_path(f)
            funcs = self.test_funcs if in_test else self.all_funcs
            for c in rec.get("classes", []):
                pc = PhpClass(fqcn=c["fqcn"], kind=c["kind"], file=f, line=c["line"], end_line=c["end_line"], doc=c.get("doc"),
                              extends=c["extends"], implements=c["implements"], traits=c["traits"], abstract=c.get("abstract", False),
                              props={p["name"]: p for p in c["props"]}, consts=c["consts"], methods={},
                              cases=c.get("cases") or [], attributes=c.get("attributes") or [],
                              cfacts=c.get("cfacts") or [],
                              templates=php_templates(c.get("doc"), c.get("templates")))
                for m in c["methods"]:
                    fn = PhpFunc(id=f"method:{pc.fqcn}::{m['name']}", name=m["name"], cls=pc.fqcn, file=f, line=m["line"],
                                 end_line=m["end_line"], doc=m.get("doc"), params=m["params"], returns=m["returns"], facts=m["facts"],
                                 static=m["static"], abstract=m["abstract"], visibility=m["visibility"],
                                 skel=m.get("skel") or [], returns_nullable=m.get("returns_nullable", False),
                                 templates=php_templates(m.get("doc"), m.get("templates")))
                    fn.attributes = m.get("attributes") or []
                    fn.attribute_args = m.get("attribute_args") or []
                    pc.methods[m["name"].lower()] = fn
                    funcs.append(fn)
                if in_test:
                    self.test_classes.add(pc.fqcn)
                self.classes[pc.fqcn] = pc
                self.lower_classes[pc.fqcn.lower()] = pc.fqcn
            for fn in rec.get("functions", []):
                pf = PhpFunc(id=f"function:{fn['name']}", name=fn["name"], cls=None, file=f, line=fn["line"], end_line=fn["end_line"],
                             doc=fn.get("doc"), params=fn["params"], returns=fn["returns"], facts=fn["facts"],
                             skel=fn.get("skel") or [], returns_nullable=fn.get("returns_nullable", False),
                             templates=php_templates(fn.get("doc"), fn.get("templates")))
                if not in_test or fn["name"].lower() not in self.functions:
                    self.functions[fn["name"].lower()] = pf
                funcs.append(pf)
            if rec.get("top"):
                sf = PhpFunc(id=f"script:{f}", name=f, cls=None, file=f, line=1, end_line=1, doc=None, params=[], returns=[], facts=rec["top"])
                self.scripts[f] = sf
                funcs.append(sf)
        # method-name index for heuristic fallback (application classes only: a test double must not make an
        # application method name ambiguous)
        self.by_name = defaultdict(list)
        for c in self.classes.values():
            if c.fqcn in self.test_classes:
                continue
            for ln, m in c.methods.items():
                self.by_name[ln].append(m)
        self.children = defaultdict(set)
        for c in self.classes.values():
            for p in c.extends + c.implements + c.traits:
                self.children[p].add(c.fqcn)

    def cls(self, name: str | None) -> PhpClass | None:
        if not name:
            return None
        name = php_head(name)
        c = self.classes.get(name)
        if c is None:
            fq = self.lower_classes.get(name.lower())
            c = self.classes.get(fq) if fq else None
        return c

    def ancestors(self, fqcn: str, include_self=True) -> list[str]:
        """Linearised ancestors: self, traits, parent chain, interfaces (incl. external names)."""
        out, seen, stack = [], set(), [php_head(fqcn) or fqcn]
        while stack:
            x = stack.pop(0)
            if x in seen:
                continue
            seen.add(x)
            out.append(x)
            c = self.cls(x)
            if c:
                stack.extend(c.traits + c.extends + c.implements)
        return out if include_self else out[1:]

    def is_test_class(self, fqcn: str) -> bool:
        return fqcn in self.test_classes

    def is_test_fn(self, fn: "PhpFunc") -> bool:
        return is_test_path(fn.file)

    def is_a(self, fqcn: str, base: str) -> bool:
        b = base.lower()
        return any(a.lower() == b for a in self.ancestors(fqcn))

    def find_method(self, fqcn: str, name: str | None) -> PhpFunc | None:
        if not name:
            return None
        ln = name.lower()
        for a in self.ancestors(fqcn):
            c = self.cls(a)
            if c and ln in c.methods:
                return c.methods[ln]
        return None

    def find_prop(self, fqcn: str, name: str | None) -> dict | None:
        for a in self.ancestors(fqcn):
            c = self.cls(a)
            if c and name in c.props:
                return c.props[name]
        return None

    def descendants(self, fqcn: str) -> set[str]:
        out, stack = set(), [fqcn]
        while stack:
            x = stack.pop()
            for ch in self.children.get(x, ()):
                if ch not in out:
                    out.add(ch)
                    stack.append(ch)
        return out

    # ---------------- types ----------------
    def norm(self, types, ctx_cls: str | None) -> set:
        out = set()
        recv = php_head(ctx_cls) if ctx_cls else None
        for t in types or []:
            if not t:
                continue
            tl = t.lower()
            head = (php_head(t) or t)
            if tl in ("self", "static", "$this") or head.lower() in ("self", "static", "$this"):
                if recv:
                    out.add(recv)
            elif tl in SCALARS or head.lower() in SCALARS:
                continue
            else:
                out.add(t.lstrip("\\"))
        return out

    def _tps_of(self, m: PhpFunc) -> list[str]:
        names = list(m.templates)
        if m.cls:
            c = self.cls(m.cls)
            if c:
                names = php_templates(None, names + list(c.templates))
        return names

    def _bind_call(self, m: PhpFunc, args: list, fn: PhpFunc, env: dict) -> dict:
        """Template bindings from a call: `@param class-string<T> $cls` with `Engine::class`, or `@param T $x`."""
        mapping, tps = {}, set(self._tps_of(m))
        if not tps:
            return mapping
        for i, p in enumerate(m.params or []):
            if i >= len(args or []):
                break
            ad = args[i]
            for pt in p.get("types") or []:
                inner = None
                if pt.lower().startswith("class-string<") and pt.endswith(">"):
                    inner = pt[pt.find("<") + 1:-1]
                elif pt in tps:
                    inner = pt
                if not inner or inner not in tps:
                    continue
                if isinstance(ad, dict) and ad.get("k") == "classconst" and ad.get("class"):
                    mapping[inner] = ad["class"]
                else:
                    at = self.type_of(ad, fn, env)
                    heads = [php_head(x) or x for x in at if not str(x).startswith("class-string")]
                    if len(heads) == 1:
                        mapping[inner] = heads[0]
        return mapping

    def _subst_types(self, types, mapping: dict) -> set:
        out = set()
        for t in types or []:
            if t in mapping:
                out.add(mapping[t])
                continue
            args = php_args(t)
            if args:
                mapped = [mapping.get(a, a) for a in args]
                out.add(f"{php_head(t)}<{','.join(mapped)}>")
            else:
                out.add(t)
        return out

    def returns_of(self, m: PhpFunc, recv_cls: str | None, mapping: dict | None = None) -> set:
        # late static binding: `static`/`self`/`$this` returns map to the receiver class (#232)
        recv = recv_cls or m.cls
        declared_raw = list(m.returns or [])
        late = any((t or "").lower() in ("self", "static", "$this") for t in declared_raw)
        mapping = dict(mapping or {})
        if recv:
            tps = []
            c = self.cls(recv)
            if c:
                tps = list(c.templates)
            args = php_args(recv)
            for i, name in enumerate(tps):
                if i < len(args) and args[i]:
                    mapping.setdefault(name, args[i])
        declared = self._subst_types(self.norm(declared_raw, php_head(recv) if recv else None), mapping)
        inferred = {t for t in m.inferred if not t.startswith("__")}
        if late:
            # `return $this` infers the declaring class; `@return static` already named the receiver
            inferred = {t for t in inferred if php_head(t) != m.cls}
        return declared | inferred

    def type_of(self, d, fn: PhpFunc, env: dict, depth=0) -> set:
        if not d or depth > 8:
            return set()
        k = d.get("k")
        if k == "this":
            return {fn.cls} if fn.cls else set()
        if k == "var":
            return set(env.get(d["n"], ()))
        if k == "classconst":
            return {f"class-string<{d['class']}>"} if d.get("class") else set()
        if k == "new":
            cname = d.get("class")
            if not cname:
                return set()
            c = self.cls(cname)
            bound = []
            if c and c.templates:
                ctor = c.methods.get("__construct")
                mapping = self._bind_call(ctor, d.get("args") or [], fn, env) if ctor else {}
                bound = [mapping.get(tp, "") for tp in c.templates]
            if bound and any(bound):
                return {f"{php_head(cname)}<{','.join(bound)}>"}
            return {cname}
        if k == "alt":
            out = set()
            for o in d["opts"]:
                out |= self.type_of(o, fn, env, depth + 1)
            return out
        if k == "prop":
            out = set()
            for t in self.type_of(d.get("of"), fn, env, depth + 1):
                for rule in self.prop_rules:
                    r = rule(self, t, d.get("n"))
                    if r:
                        out |= r
                if self.cls(t):
                    p = self.find_prop(t, d.get("n"))
                    if p:
                        mapping = {}
                        c = self.cls(t)
                        args = php_args(t)
                        if c:
                            for i, name in enumerate(c.templates):
                                if i < len(args) and args[i]:
                                    mapping[name] = args[i]
                        out |= self._subst_types(self.norm(p.get("types"), t), mapping)
            return out
        if k == "sprop":
            c = d.get("class")
            p = self.find_prop(c, d.get("n")) if c and self.cls(c) else None
            return self.norm(p.get("types"), c) if p else set()
        if k == "mcall":
            out = set()
            for t in self.type_of(d.get("of"), fn, env, depth + 1):
                for rule in self.method_call_rules:
                    r = rule(self, t, d.get("m"), d.get("args", []))
                    if r:
                        out |= r
                if self.cls(t):
                    m = self.find_method(t, d.get("m"))
                    if m:
                        out |= self.returns_of(m, t, self._bind_call(m, d.get("args") or [], fn, env))
            return out
        if k == "scall":
            c, out = d.get("class"), set()
            for rule in self.static_call_rules:
                r = rule(self, c, d.get("m"), d.get("args", []))
                if r:
                    out |= r
            if c and self.cls(c):
                m = self.find_method(c, d.get("m"))
                if m:
                    out |= self.returns_of(m, c, self._bind_call(m, d.get("args") or [], fn, env))
            return out
        if k == "func":
            out = set()
            for rule in self.func_rules:
                r = rule(self, d.get("n"), d.get("args", []))
                if r:
                    out |= r
            f = self.functions.get((d.get("n") or "").lower())
            if f:
                out |= self.returns_of(f, None, self._bind_call(f, d.get("args") or [], fn, env))
            return out
        if k == "elem":
            out = set()
            for t in self.type_of(d.get("of"), fn, env, depth + 1):
                if t.startswith("collection:"):
                    out.add(t.split(":", 1)[1])
            return out
        return set()

    def infer_env(self, fn: PhpFunc) -> dict:
        env = defaultdict(set)
        for p in fn.params:
            env[p["name"]] |= self.norm(p.get("types"), fn.cls)
        assigns = [f for f in fn.facts if f["t"] in ("assign", "vartype")]
        for _ in range(3):
            changed = False
            for f in assigns:
                v = f["var"]
                new = self.norm(f["types"], fn.cls) if f["t"] == "vartype" else self.type_of(f["expr"], fn, env)
                if new - env[v]:
                    env[v] |= new
                    changed = True
            if not changed:
                break
        return env

    def run_inference(self, iterations=3):
        self._infer(self.all_funcs, iterations)
        self._infer(self.test_funcs, iterations)   # after the application, so tests see its inferred return types
        self._infer_prop_types()

    def _infer_prop_types(self):
        """An untyped property assigned from a factory or a typed call (`$this->shop = makeShop()`) takes that type (#109)."""
        for fn in list(self.all_funcs) + list(self.test_funcs):
            if not fn.cls:
                continue
            env = fn.env or {}
            for f in fn.facts:
                if f.get("t") != "fetch" or not f.get("write"):
                    continue
                if (f.get("recv") or {}).get("k") != "this":
                    continue
                p = self.find_prop(fn.cls, f.get("prop"))
                if not p or p.get("types"):
                    continue
                ts = [php_head(t) or t for t in self.type_of(f.get("expr"), fn, env) if t and self.cls(t)]
                if ts:
                    p["types"] = sorted(set(ts))

    def _infer(self, funcs, iterations):
        for _ in range(iterations):
            changed = 0
            for fn in funcs:
                fn.env = self.infer_env(fn)
                inf = set()
                for f in fn.facts:
                    if f["t"] == "return" and not f.get("ctx"):  # ignore returns inside closures
                        inf |= self.type_of(f["expr"], fn, fn.env)
                if inf - fn.inferred:
                    fn.inferred |= inf
                    changed += 1
            if not changed:
                break

    # ---------------- graph emission ----------------
    def emit_declarations(self):
        b = self.b
        for c in self.classes.values():
            ta = {"test": True} if c.fqcn in self.test_classes else {}
            cid = b.add_node(c.kind, c.fqcn, name=c.fqcn.split("\\")[-1], fqn=c.fqcn, file=c.file, line=c.line,
                             end_line=c.end_line, module=module_of(c.file), doc=c.doc, lang="php",
                             attrs={**({"abstract": c.abstract} if c.abstract else {}), **ta})
            for rel, kind in ((c.extends, "EXTENDS"), (c.implements, "IMPLEMENTS"), (c.traits, "USES_TRAIT")):
                for p in rel:
                    pc = self.cls(p)
                    tid = f"{pc.kind}:{pc.fqcn}" if pc else b.add_node("external_class", p, name=p.split("\\")[-1], fqn=p, lang="php")
                    b.add_edge(cid, tid, kind, c.file, c.line, EXACT)
            for p in c.props.values():
                pid = b.add_node("property", f"{c.fqcn}::${p['name']}", name=f"${p['name']}", fqn=f"{c.fqcn}::${p['name']}",
                                 file=c.file, line=p.get("line"), module=module_of(c.file), doc=p.get("doc"), lang="php",
                                 attrs={**({"types": p.get("types"), "default": p.get("default")} if (p.get("types") or p.get("default") is not None) else {}),
                                        **self._stored_attrs(p), **ta})
                b.add_edge(cid, pid, "CONTAINS", c.file, p.get("line"), EXACT)
            for kind, vals in (("enum_case", c.cases), ("constant", c.consts)):     # #84
                for v in vals:
                    vid = b.add_node(kind, f"{c.fqcn}::{v['name']}", name=v["name"], fqn=f"{c.fqcn}::{v['name']}",
                                     file=c.file, line=v.get("line"), module=module_of(c.file), lang="php", attrs={**ta})
                    b.add_edge(cid, vid, "CONTAINS", c.file, v.get("line"), EXACT)
            for m in c.methods.values():
                b.add_node("method", f"{c.fqcn}::{m.name}", name=m.name, fqn=f"{c.fqcn}::{m.name}", file=c.file, line=m.line,
                           end_line=m.end_line, module=module_of(c.file), doc=m.doc, lang="php",
                           attrs={**{k: v for k, v in (("visibility", m.visibility), ("static", m.static), ("abstract", m.abstract)) if v and v != "public"}, **ta})
                b.add_edge(cid, m.id, "CONTAINS", c.file, m.line, EXACT)
                if m.name.lower() == "__construct":
                    for p in m.params:
                        for t in self.norm(p.get("types"), c.fqcn):
                            tc = self.cls(t)
                            if tc:
                                b.add_edge(cid, f"{tc.kind}:{tc.fqcn}", "INJECTS", c.file, p.get("line"), EXACT, param=p["name"])
            # dispatch edges to overriding / implementing methods
            for a in self.ancestors(c.fqcn, include_self=False):
                ac = self.cls(a)
                if not ac:
                    continue
                for ln, m in c.methods.items():
                    if ln in ac.methods and ln != "__construct":
                        kind = "IMPLEMENTED_BY" if (ac.kind == "interface" or ac.methods[ln].abstract) else "OVERRIDDEN_BY"
                        b.add_edge(ac.methods[ln].id, m.id, kind, c.file, m.line, RESOLVED)
        for f in self.functions.values():
            b.add_node("function", f.name, name=f.name, fqn=f.name, file=f.file, line=f.line, end_line=f.end_line,
                       module=module_of(f.file), doc=f.doc, lang="php", attrs={"test": True} if is_test_path(f.file) else {})
        for s in self.scripts.values():
            b.add_node("script", s.file, name=s.file, file=s.file, line=1, module=module_of(s.file), lang="php",
                       attrs={"test": True} if is_test_path(s.file) else {})
        self._emit_global_consts()

    def _emit_global_consts(self):
        """Global constants: `define('NAME', ...)` and file-level `const NAME = ...` (namespaced: `App\\NAME`) become
        `constant:` nodes (attrs.global); also the name index READS_CONST's heuristic fallback uses."""
        b = self.b
        self.gconsts: dict[str, str] = {}
        for fn in self.all_funcs:
            for f in fn.facts:
                if f.get("t") != "gconst" or not f.get("n"):
                    continue
                n = f["n"]
                vid = b.add_node("constant", n, name=n.split("\\")[-1], fqn=n, file=fn.file, line=f.get("line"),
                                 module=module_of(fn.file), lang="php", attrs={"global": True, **({"define": True} if f.get("define") else {})})
                self.gconsts[n.lower()] = vid
                if fn.id.startswith("script:"):
                    b.add_edge(fn.id, vid, "CONTAINS", fn.file, f.get("line"), EXACT)
        by_name = defaultdict(set)
        for c in self.classes.values():
            if c.fqcn in self.test_classes:
                continue
            for kind, vals in (("enum_case", c.cases), ("constant", c.consts)):
                for v in vals:
                    by_name[v["name"]].add(f"{kind}:{c.fqcn}::{v['name']}")
        for n, vid in self.gconsts.items():
            by_name[n.split("\\")[-1]].add(vid)
        self._const_names = by_name

    def _read_const(self, src: str, file: str, line, vid: str | None, how: str, conf: str = RESOLVED):
        """READS_CONST `src` -> constant / enum case `vid` at `line` (recorded next to the older USES_VALUE edge, which stays)."""
        if vid and self.b.has(vid):
            self.stats["const_reads"] += 1
            self.b.add_edge(src, vid, "READS_CONST", file, line, conf, how=how)
            return True
        return False

    def _const_guess(self, src: str, file: str, line, name: str):
        """A `Foo::BAR` whose class is not in the project, or `$x::BAR` whose class is unknown: the one project constant
        or enum case named BAR, as a heuristic edge; nothing when the name is ambiguous or absent."""
        ids = self._const_names.get(name) or ()
        if len(ids) == 1 and self._read_const(src, file, line, next(iter(ids)), "name", HEURISTIC):
            self.stats["const_reads_heuristic"] += 1
        else:
            self.stats["const_reads_unresolved"] += 1

    def _classref_const(self, src: str, file: str, f: dict):
        """READS_CONST for a `Class::NAME` fact: the class resolves (self / static / parent / imported alias / FQN) and declares
        or inherits NAME -> resolved; the class is not in the project -> heuristic by unique name."""
        name = f.get("const")
        if not name or name == "class":
            return
        c = self.cls(f["class"])
        if c:
            self._read_const(src, file, f.get("line"), self.value_of(c.fqcn, name), "class")
        else:
            self._const_guess(src, file, f.get("line"), name)

    def _emit_class_consts(self):
        """Constant reads at class level (property defaults, constant and enum case values, attribute arguments): the edge
        starts at the class, interface, trait or enum."""
        for c in self.classes.values():
            for f in c.cfacts:
                if f.get("t") == "classref" and f.get("class"):
                    self._classref_const(f"{c.kind}:{c.fqcn}", c.file, f)
                elif f.get("t") == "constref":
                    self._gconst_read(f"{c.kind}:{c.fqcn}", c.file, f)

    def _gconst_read(self, src: str, file: str, f: dict):
        for key in (f.get("ns"), f.get("n")):
            vid = self.gconsts.get((key or "").lower())
            if vid and self._read_const(src, file, f.get("line"), vid, "global"):
                return

    @staticmethod
    def _is_stored(p: dict | None) -> bool:
        """A declared (or constructor-promoted) instance property; not a docblock `@property` (Laravel's magic
        attributes, which are columns) and not a static one."""
        return bool(p) and p.get("src") != "doc" and not p.get("static")

    def _stored_attrs(self, p: dict) -> dict:
        if not self._is_stored(p):
            return {}
        return {"property": "stored", **({"promoted": True} if p.get("promoted") else {})}

    def _prop_owner(self, fqcn: str, name: str) -> str | None:
        """The class (`fqcn` or an ancestor / used trait) that declares instance property `name`."""
        for a in self.ancestors(fqcn):
            c = self.cls(a)
            if c and name in c.props:
                return c.fqcn if self._is_stored(c.props[name]) else None
        return None

    @classmethod
    def _recv_text(cls, r: dict | None, depth: int = 0) -> str:
        """`$cart`, `$this->pricer`, `$a->b->c`; `(call)` / `(expr)` for anything else."""
        k = (r or {}).get("k")
        if k == "this":
            return "$this"
        if k == "var" and r.get("n"):
            return f"${r['n']}"
        if k == "prop" and r.get("n") and depth < 3:
            return f"{cls._recv_text(r.get('of'), depth + 1)}->{r['n']}"[:40]
        return "(call)" if k in ("call", "mcall", "scall") else "(expr)"

    def _emit_prop(self, fn: "PhpFunc", f: dict, ctx: "ResolveCtx"):
        """`$this->x` / `$obj->x` reads and writes of a declared property (#88): READS_PROP / WRITES_PROP onto the
        `property:` node. A plain `= v` is a write; `+=`, `++`, `[]=` / `[k] =` (`via: item`) and `unset()` are
        writes with `via` (the walk also records them as reads). `$this` binds exactly; a typed receiver (a
        parameter, a typed property, a local built by `new`) binds resolved; an unknown one binds nothing."""
        name, recv = f.get("prop"), f.get("recv") or {}
        if not name:
            return
        this = recv.get("k") == "this"
        write = f["t"] == "pwrite" or bool(f.get("write"))
        owners = []
        for t in (ctx.type_of(recv) if recv else ()):
            o = self.cls(t) and self._prop_owner(t, name)
            if o and o not in owners:
                owners.append(o)
        if not owners:
            self.stats["property_refs_unresolved"] += 1
            return
        for o in owners:
            self.stats["property_writes" if write else "property_reads"] += 1
            self.b.add_edge(fn.id, f"property:{o}::${name}", "WRITES_PROP" if write else "READS_PROP", fn.file,
                            f.get("line"), EXACT if this else RESOLVED,
                            receiver="this" if this else self._recv_text(recv),
                            **({"via": f["via"]} if f.get("via") else {}))

    def value_of(self, fqcn: str, name: str | None) -> str | None:
        """The enum case or class constant `Class::NAME` names: the class's own, else an ancestor's or an
        implemented interface's (constants are inherited; enum cases are not)."""
        if not name or name == "class":
            return None
        for i, a in enumerate([fqcn] + [x for x in self.ancestors(fqcn, include_self=False) if x != fqcn]):
            ac = self.cls(a)
            if ac is None:
                continue
            if i == 0 and any(v["name"] == name for v in ac.cases):
                return f"enum_case:{ac.fqcn}::{name}"
            if any(v["name"] == name for v in ac.consts):
                return f"constant:{ac.fqcn}::{name}"
        return None

    def fn_node_exists(self, fn: PhpFunc) -> bool:
        return self.b.has(fn.id)

    def emit_references(self):
        self._dflt_edges = defaultdict(list)      # function id -> [(parameter, callee, kind)] of its defaults (#212)
        self._emit_refs(self.all_funcs, self.fact_handlers)
        # test code: calls / instantiations / class refs plus the test-only handlers; framework handlers (columns,
        # bindings, schedules, listeners...) never run on tests, so a test cannot add facts to the application graph
        self._emit_refs(self.test_funcs, self.test_fact_handlers)
        self._emit_class_consts()

    def _emit_refs(self, funcs, handlers):
        b = self.b
        self._dflt_sites = []
        if not hasattr(self, "_dflt_edges"):
            self._dflt_edges = defaultdict(list)
        for fn in funcs:
            ctx = ResolveCtx(self, fn)
            for i, f in enumerate(fn.facts):
                b.current_gate = fn.dead.get(i)
                t = f["t"]
                line = f.get("line")
                da = {"default_arg": f["default_arg"]} if f.get("default_arg") else {}
                if t == "call":
                    self._emit_call(fn, f, ctx, da)
                elif t == "new" and f.get("class"):
                    c = self.cls(f["class"])
                    if c:
                        b.add_edge(fn.id, f"{c.kind}:{c.fqcn}", "INSTANTIATES", fn.file, line, EXACT, **da)
                        ctor = self.find_method(c.fqcn, "__construct")
                        if da:
                            self._dflt_edges[fn.id].append((da["default_arg"], f"{c.kind}:{c.fqcn}", "INSTANTIATES"))
                        if ctor:
                            b.add_edge(fn.id, ctor.id, "CALLS", fn.file, line, EXACT, **da)
                            self._dflt_sites.append((fn, ctor, f))
                            if da:
                                self._dflt_edges[fn.id].append((da["default_arg"], ctor.id, "CALLS"))
                elif t in ("fetch", "pwrite"):
                    self._emit_prop(fn, f, ctx)
                elif t == "classref" and f.get("class"):
                    c = self.cls(f["class"])
                    if c:
                        b.add_edge(fn.id, f"{c.kind}:{c.fqcn}", "REFERENCES", fn.file, line, EXACT)
                        vid = self.value_of(c.fqcn, f.get("const"))
                        if vid:
                            b.add_edge(fn.id, vid, "USES_VALUE", fn.file, line, EXACT)
                    self._classref_const(fn.id, fn.file, f)
                elif t == "cdyn":
                    types = [x for x in ctx.type_of(f.get("recv")) if self.cls(x)] if f.get("recv") else []
                    hit = [self.value_of(x, f.get("const")) for x in types]
                    if any(hit):
                        for vid in dict.fromkeys(h for h in hit if h):
                            self._read_const(fn.id, fn.file, line, vid, "typed")
                    elif not types:
                        self._const_guess(fn.id, fn.file, line, f.get("const"))
                elif t == "constref":
                    self._gconst_read(fn.id, fn.file, f)
                for h in handlers:
                    h(self, fn, f, ctx)
            b.current_gate = None
        self._omitted_defaults()

    def _omitted_defaults(self):
        """A call that leaves out a defaulted argument runs the default (`Clock $clock = new SystemClock()`): an edge
        from the caller to what the default calls, at the call site, with `omits_default` and `default_of` (#212)."""
        n = 0
        for fn, m, f in self._dflt_sites:
            defs = self._dflt_edges.get(m.id)
            if not defs:
                continue
            args = f.get("args") or []
            if any(a.get("k") == "variadic" or a.get("unpack") for a in args) or len(args) > 13:
                continue
            named = {a["named"] for a in args if a.get("named")}
            pos = sum(1 for a in args if not a.get("named"))
            params = m.params or []
            given = {p["name"] for p in params[:pos]} | named
            left = {p["name"] for p in params if p.get("default") and p["name"] not in given}
            for label, dst, kind in defs:
                if label in left and dst != fn.id:
                    self.b.add_edge(fn.id, dst, kind, fn.file, f.get("line"), RESOLVED, omits_default=label, default_of=m.id)
                    n += 1
        if n:
            self.stats["default_argument_sites"] += n

    def call_targets(self, fn: PhpFunc, f: dict, ctx: ResolveCtx) -> tuple[list, str]:
        """Resolve a call fact to (targets [(PhpFunc, confidence)], status)."""
        kind = f["kind"]
        if kind == "static":
            c = f.get("class")
            cl = self.cls(c) if c else None
            if cl:
                m = self.find_method(c, f.get("m"))
                if m:
                    # inherited static / class call through a subclass: `Sub::make()` lands on `Base::make` (#109)
                    owner = self.cls(m.cls) if m.cls else None
                    if owner is not None and owner.fqcn != cl.fqcn:
                        self.last_recv = [f"{cl.kind}:{cl.fqcn}"]
                    return [(m, EXACT)], "resolved"
            return [], "unresolved_static"
        if kind == "func":
            pf = self.functions.get((f.get("n") or "").lower())
            return ([(pf, EXACT)], "resolved") if pf else ([], "func")
        recv = f.get("recv") or {}
        types = ctx.type_of(recv)
        out = []
        self.last_recv = []
        for t in types:
            c = self.cls(t)
            if c:
                m = self.find_method(t, f.get("m"))
                if m and c.methods.get((f.get("m") or "").lower()) is not m:
                    self.last_recv.append(f"{c.kind}:{c.fqcn}")    # found on an ancestor: the receiver (attrs.recv, #62)
                if m and all(m is not o for o, _ in out):
                    out.append((m, EXACT if recv.get("k") == "this" else RESOLVED))
        if out:
            return out, "resolved"
        if types:
            return [], "typed_external"
        name = (f.get("m") or "").lower()
        cands = self.by_name.get(name, [])
        if len(cands) == 1 and name not in HEURISTIC_STOP and len(name) >= 5 and not name.startswith("__"):
            return [(cands[0], HEURISTIC)], "heuristic"
        return [], "unresolved_method"

    def _emit_call(self, fn: PhpFunc, f: dict, ctx: ResolveCtx, da: dict | None = None):
        b, line, kind = self.b, f.get("line"), f["kind"]
        self.stats[f"calls_{kind}"] += 1
        self.last_recv = []
        targets, status = self.call_targets(fn, f, ctx)
        # #148: `$this->m()` dispatches on the object the caller runs on, `parent::m()` does not dispatch at all;
        # downstream / routes --writes narrow the override hops after these calls by the receiver's class chain
        scope = {}
        if kind == "method" and (f.get("recv") or {}).get("k") == "this":
            scope["this"] = True
        elif kind == "static" and f.get("parentcall") and fn.cls:
            scope["parent"] = True
            own = self.cls(fn.cls)
            if own and not self.last_recv:
                self.last_recv = [f"{own.kind}:{own.fqcn}"]
        da = da or {}
        for m, conf in targets:
            if conf == HEURISTIC:
                b.add_edge(fn.id, m.id, "CALLS", fn.file, line, HEURISTIC, via="unique-method-name", **da)
            else:
                b.add_edge(fn.id, m.id, "CALLS", fn.file, line, conf,
                           **({"recv": sorted(set(self.last_recv))} if self.last_recv else {}), **scope, **da)
                self._dflt_sites.append((fn, m, f))
            if da:
                self._dflt_edges[fn.id].append((da["default_arg"], m.id, "CALLS"))
        if status == "resolved":
            self.stats["calls_resolved"] += 1
        elif status == "heuristic":
            self.stats["calls_heuristic"] += 1
        elif status in ("typed_external", "unresolved_static", "unresolved_method"):
            self.stats[f"calls_{status}"] += 1


class PhpPlugin(LanguagePlugin):
    name = "php"

    def detect(self, project: Project) -> bool:
        return project.exists("composer.json") or any(project.root.glob("*.php"))

    def prerequisite_problem(self, project: Project) -> str | None:
        if not shutil.which("php"):
            return "php not installed (PHP 8.2+ is needed for the PHP extractor)"
        if not extractors.status("php")["installed"] and not shutil.which("composer"):
            return "PHP extractor dependencies missing and Composer not installed: install Composer, then run `cg setup php`"
        return None

    def list_files(self, project: Project) -> list[str]:
        # tests/ is indexed as test code (cg_code_graph/tests_index.py keeps it out of the application graph)
        # Composer vendor/, Laravel storage/ and bootstrap/cache/ at the root (cg_code_graph/presets/php.yaml) + .cg.yaml
        rules = path_rules(project, "php")
        out = []
        for dp, dns, fns in os.walk(project.root):
            rd = rel_dir(project.root, dp)
            dns[:] = rules.prune(rd, dns)
            pre = rd + "/" if rd else ""
            for fn in fns:
                if fn.endswith(".php") and not fn.startswith("._") and keep_file(os.path.join(dp, fn)) \
                        and not rules.excluded(pre + fn):
                    out.append(pre + fn)
        return sorted(out)

    def extract(self, project: Project) -> list[dict]:
        files = self.list_files(project)
        exdir = extractors.ensure("php")

        def run_shard(shard: list[str]) -> list[dict]:
            with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fl:
                fl.write("\n".join(shard))
                name = fl.name
            try:
                res = subprocess.run(["php", str(exdir / EXTRACTOR.name), str(project.root), name],
                                     capture_output=True, text=True, check=True)
            finally:
                os.unlink(name)
            return [json.loads(line) for line in res.stdout.splitlines() if line.strip()]

        records = [r for part in map_shards(run_shard, files) for r in part]
        records.sort(key=lambda r: r.get("file") or "")
        return records

    def index(self, project: Project, builder: GraphBuilder, frameworks: list[FrameworkPlugin]) -> dict:
        t0 = time.perf_counter()
        records = self.extract(project)
        t_extract = time.perf_counter() - t0
        self.file_report = {"seen": [r["file"] for r in records if r.get("file")],
                            "parse_failed": [r["file"] for r in records if r.get("error") and r.get("file")],
                            # `Syntax error, unexpected '}' on line 12`: the line for coverage (#73)
                            "syntax_errors": {r["file"]: [[int(m.group(1))] * 2] if (m := re.search(r"on line (\d+)", r["error"])) else []
                                              for r in records if r.get("error") and r.get("file")}}
        prog = PhpProgram(project, records, builder)
        self.program = prog
        for fw in frameworks:
            fw.register_hooks(prog)
        t1 = time.perf_counter()
        prog.run_inference()
        gate_stats = {}
        self.gate_predicates = []
        for sc in (project.options.get("gates") or [])[:1]:  # beta: one scenario per index
            from .gating import GateEvaluator
            tg = time.time()
            ev = GateEvaluator(prog, sc)
            gate_stats[sc["name"]] = ev.run()
            gate_stats[sc["name"]]["seconds"] = round(time.time() - tg, 2)
            self.gate_predicates += [(sc["name"], mid, json.dumps(v), how) for mid, (v, how) in ev.predicates.items()]
        prog.emit_declarations()
        prog.emit_references()
        stats = {"files": len(records), "parse_errors": sum(1 for r in records if r.get("error")),
                 "classes": len(prog.classes) - len(prog.test_classes), "functions": len(prog.all_funcs),
                 "test_files": sum(1 for r in records if is_test_path(r["file"])), "test_functions": len(prog.test_funcs),
                 "extract_seconds": round(t_extract, 2), "resolve_seconds": round(time.perf_counter() - t1, 2),
                 "timings": {"parse_extract": round(t_extract, 4), "resolve": round(time.perf_counter() - t1, 4)}}
        stats.update(dict(prog.stats))
        if gate_stats:
            stats["gates"] = gate_stats
        from .external import contribute as php_ext
        if (pe := php_ext(project, builder)):
            stats["php_external"] = pe
        from .http_client import emit_http_clients
        stats.update(emit_http_clients(prog, builder, project))
        return stats
