"""Python language plugin (stdlib `ast`, no code execution).

Parses every .py file once and builds:
  * a module table (dotted names under each source root, detected or configured: see `roots.py`), with import
    resolution (absolute, relative, `import a.b as c`, re-exports through `__init__`, `from x import *`);
  * symbol tables for classes / functions / methods (nested functions and lambdas collapse into their
    enclosing definition) and class bases resolved to local classes or external dotted names
    (`django.db.models.Model`);
  * a flow-insensitive per-function type inference: assignments, annotations (incl. Optional/list),
    `self.x = ...` attributes, `for x in ...`, return annotations; framework plugins extend it with
    `attr_rules` / `call_rules` (e.g. Django `Model.objects.filter()` -> queryset of Model);
  * edges: IMPORTS, CALLS (exact: direct names / self / class instantiation; resolved: inferred
    receiver type; heuristic: unique method name), INSTANTIATES, EXTENDS, CONTAINS, READS_ENV
    (os.environ / os.getenv / django-environ / python-decouple), REFERENCES_FN (functions used as values) and
    CALLS via="collection" (calls through dispatch tables);
  * `script` entry nodes for `__main__` blocks, `pkg/__main__.py` and packaging entry points, plus MCP / click /
    typer registrations (see `refs.py`).

Framework plugins (Django) get the `PyProgram` as their context and walk function bodies with
`prog.infer()` / `prog.resolve_call()`.
"""
from __future__ import annotations

import ast
import gc
import os
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator

from ...core.model import EXACT, HEURISTIC, RESOLVED
from ... import presets
from ...core.fsutil import keep_file
from ...core.paths import rel_dir, rules as path_rules
from ...core.plugin import FrameworkPlugin, GraphBuilder, LanguagePlugin, Project, gc_paused
from ...core.jobs import map_ordered, parallel_enabled
from .roots import RootPlan, import_names, scripts_tests_run
from .parse_worker import MAX_FILE_BYTES as _MAX_FILE_BYTES, PEP758_EXCEPT, parse_python_file as _parse_python_file, parse_source

# virtualenvs, caches, build output, static/ and media/ (cg_code_graph/presets/python.yaml; .cg.yaml skip_dirs adjusts them)
SKIP_DIRS = presets.skip_dirs("python")
# directories that never hold project code when deciding whether a repository has Python at all
DETECT_SKIP = presets.skip_dirs("python", "skip_dirs", "detect_skip_dirs")
MAX_FILE_BYTES = _MAX_FILE_BYTES
# method names too generic for the unique-name fallback
STOP_METHODS = {"get", "set", "save", "delete", "update", "filter", "all", "items", "keys", "values", "append", "extend",
                "add", "remove", "pop", "clear", "copy", "run", "call", "send", "close", "open", "read", "write", "start",
                "stop", "create", "list", "retrieve", "destroy", "format", "join", "split", "strip", "replace", "encode",
                "decode", "load", "loads", "dump", "dumps", "first", "last", "count", "exists", "order_by", "exclude",
                "next", "iter", "log", "info", "debug", "warning", "error", "exception", "handle", "process", "execute",
                "render", "clean", "validate", "is_valid", "to_representation", "to_internal_value", "as_view", "dispatch",
                "setup", "teardown", "setUp", "tearDown", "main", "lower", "upper", "sort", "index", "insert", "connect",
                "disconnect", "receive", "emit", "apply", "map", "reduce", "flush", "reset", "refresh", "build", "parse",
                "serialize", "deserialize", "post", "put", "patch", "head", "options", "partial_update", "perform_create",
                "perform_update", "perform_destroy", "get_queryset", "get_object", "get_serializer", "get_context_data",
                "form_valid", "form_invalid", "has_permission", "has_object_permission", "authenticate", "init", "submit"}


ASYNC_WRAPPERS = {"sync_to_async", "async_to_sync", "database_sync_to_async", "run_sync"}


def _default_call_params(fn) -> dict[int, str]:
    """id(call node) -> parameter name, for calls inside a parameter default (`def render(gamut=current_gamut())`).
    Python evaluates a default once, when the `def` runs, so only the declaration edge is marked (#212)."""
    a = getattr(fn, "args", None)
    if a is None:
        return {}
    pos = list(a.posonlyargs) + list(a.args)
    pairs = list(zip(pos[len(pos) - len(a.defaults):], a.defaults)) + \
        [(k, d) for k, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
    out = {}
    for arg, d in pairs:
        for n in ast.walk(d):
            if isinstance(n, ast.Call):
                out[id(n)] = arg.arg
    return out


def _recv_attr(prog, call, tgt) -> dict:
    """{"recv": [class ids]} for a call on a receiver whose class inherits the target method, else {}."""
    r = prog.recv.get((id(call.func), id(tgt)))
    return {"recv": list(r)} if r else {}


_PY_PARENTS: dict[int, dict] = {}
_PY_BRANCH_STOP = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.Module)


def _py_parents(root: ast.AST) -> dict:
    """Child -> parent for every node under `root` (cached for the index run)."""
    key = id(root)
    got = _PY_PARENTS.get(key)
    if got is not None:
        return got
    parents: dict = {}
    for n in ast.walk(root):
        for c in ast.iter_child_nodes(n):
            parents[c] = n
    _PY_PARENTS[key] = parents
    return parents


def _py_in(node: ast.AST | None, target: ast.AST) -> bool:
    return node is not None and (node is target or any(n is target for n in ast.walk(node)))


def _py_in_nodes(nodes, target: ast.AST) -> bool:
    return any(_py_in(n, target) for n in nodes or ())


def construction_branch(call: ast.AST, root: ast.AST) -> dict:
    """The innermost `if` / `else` / ternary / `match` case around a construction (#88): attrs.branch
    (`if editing`, `else of if editing`, `case 'cart'`) and attrs.branch_line. A construction in the
    condition itself is not in a branch."""
    parents = _py_parents(root)
    prev, x = call, parents.get(call)
    while x is not None and not isinstance(x, _PY_BRANCH_STOP):
        if isinstance(x, ast.If):
            if _py_in(x.test, call):
                prev, x = x, parents.get(x)
                continue
            try:
                cond = ast.unparse(x.test)
            except Exception:  # noqa: BLE001
                cond = "…"
            lab = f"if {cond}"
            if _py_in_nodes(x.orelse, call):
                lab = "else of " + lab
            return {"branch": re.sub(r"\s+", " ", lab)[:80], "branch_line": x.lineno}
        if isinstance(x, ast.IfExp):
            if _py_in(x.test, call):
                prev, x = x, parents.get(x)
                continue
            try:
                cond = ast.unparse(x.test)
            except Exception:  # noqa: BLE001
                cond = "…"
            lab = f"{cond} ?"
            if _py_in(x.orelse, call):
                lab = "else of " + lab
            return {"branch": re.sub(r"\s+", " ", lab)[:80], "branch_line": x.lineno}
        if isinstance(x, ast.Match):
            for case in x.cases:
                if _py_in_nodes(case.body, call):
                    try:
                        pat = ast.unparse(case.pattern)
                    except Exception:  # noqa: BLE001
                        pat = "…"
                    lab = "case _" if pat == "_" else f"case {pat}"
                    return {"branch": re.sub(r"\s+", " ", lab)[:80], "branch_line": getattr(case.pattern, "lineno", x.lineno)}
        prev, x = x, parents.get(x)
    return {}


# #78: steps one top-level type inference may take (nested infer calls); beyond it the type is unknown
INFER_BUDGET = 5000


@dataclass
class FuncInfo:
    name: str
    qual: str            # dotted fqn (module.Class.method / module.func)
    module: "ModInfo"
    node: Any
    cls: "ClassInfo | None" = None
    kind: str = "function"   # function | method
    decorators: list = field(default_factory=list)

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.qual}"

    @property
    def line(self) -> int:
        return self.node.lineno

    @property
    def file(self) -> str:
        return self.module.file


@dataclass
class ClassInfo:
    name: str
    qual: str
    module: "ModInfo"
    node: Any
    bases: list = field(default_factory=list)          # ast exprs
    methods: dict = field(default_factory=dict)        # name -> FuncInfo
    attrs: dict = field(default_factory=dict)          # class-level name -> (value ast, line, annotation ast)
    inner: dict = field(default_factory=dict)          # nested classes (Meta, Config) -> ast.ClassDef
    decorators: list = field(default_factory=list)
    self_attrs: dict = field(default_factory=dict)     # self.x = value  -> [value ast]
    self_attr_lines: dict = field(default_factory=dict)  # self.x -> line of its first assignment (#88 field nodes)
    outer: "ClassInfo | None" = None
    tparams: list = field(default_factory=list)        # Generic[T] / Protocol[T] parameter names (#232)

    @property
    def id(self) -> str:
        return f"class:{self.qual}"

    @property
    def line(self) -> int:
        return self.node.lineno

    @property
    def file(self) -> str:
        return self.module.file


@dataclass
class ModInfo:
    name: str
    file: str
    tree: Any
    is_pkg: bool = False
    imports: dict = field(default_factory=dict)       # local name -> ("mod", dotted) | ("sym", module, name) | ("modprefix", dotted)
    star: list = field(default_factory=list)          # modules star-imported
    classes: dict = field(default_factory=dict)       # top-level name -> ClassInfo
    funcs: dict = field(default_factory=dict)         # top-level name -> FuncInfo
    vars: dict = field(default_factory=dict)          # module-level name -> [(value ast, line, annotation)]
    all_classes: list = field(default_factory=list)   # incl. nested
    import_nodes: list = field(default_factory=list)  # every Import / ImportFrom statement (ast.walk order)

    @property
    def id(self) -> str:
        return f"module:{self.name}"

    @property
    def package(self) -> str:
        return self.name if self.is_pkg else self.name.rpartition(".")[0]


# --------------------------------------------------------------------------- helpers

def dotted(e) -> str | None:
    """a.b.c for Name/Attribute chains, else None."""
    parts = []
    while isinstance(e, ast.Attribute):
        parts.append(e.attr)
        e = e.value
    if isinstance(e, ast.Name):
        parts.append(e.id)
        return ".".join(reversed(parts))
    return None


def const_str(e) -> str | None:
    if isinstance(e, ast.Constant) and isinstance(e.value, str):
        return e.value
    return None


def kwarg(call: ast.Call, name: str):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _child_nodes(node):
    """Faster ``ast.iter_child_nodes``: walk ``_fields`` without ``iter_fields``."""
    for name in node._fields:
        v = getattr(node, name, None)
        if isinstance(v, ast.AST):
            yield v
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, ast.AST):
                    yield item


def walk_body(node) -> tuple[ast.AST, ...]:
    """ast.walk over a def's body including nested defs/lambdas (they collapse into the enclosing def),
    but not into nested classes (those are their own symbols). Cached on the node: later passes reuse it."""
    cached = getattr(node, "_cg_walk_body", None)
    if cached is not None:
        return cached
    out: list[ast.AST] = []
    stack = list(_child_nodes(node))
    while stack:
        n = stack.pop()
        out.append(n)
        if type(n) is ast.ClassDef:
            continue
        stack.extend(_child_nodes(n))
    cached = tuple(out)
    try:
        node._cg_walk_body = cached
    except (AttributeError, TypeError):
        pass
    return cached


def _import_nodes(tree) -> list:
    """Import / ImportFrom nodes in ``ast.walk`` (BFS) order."""
    out = []
    todo = deque([tree])
    while todo:
        n = todo.popleft()
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            out.append(n)
        todo.extend(_child_nodes(n))
    return out


def ann_base(e) -> Any:
    """Strip Optional[X] / X | None / Annotated[X, ...] / 'X' strings. Returns (expr, container) where
    container is 'list' for list[X]/List[X]/Sequence[X]/QuerySet[X], else None."""
    if isinstance(e, ast.Constant) and isinstance(e.value, str):
        try:
            e = ast.parse(e.value, mode="eval").body
        except SyntaxError:
            return None, None
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.BitOr):
        for side in (e.left, e.right):
            if not (isinstance(side, ast.Constant) and side.value is None):
                return ann_base(side)
    if isinstance(e, ast.Subscript):
        head = (dotted(e.value) or "").split(".")[-1]
        sl = e.slice
        if head in ("Optional", "Annotated", "Required", "NotRequired", "Final", "ClassVar", "Type"):
            inner = sl.elts[0] if isinstance(sl, ast.Tuple) else sl
            return ann_base(inner)
        if head == "Union" and isinstance(sl, ast.Tuple):
            non_none = [x for x in sl.elts if not (isinstance(x, ast.Constant) and x.value is None)]
            if len(non_none) == 1:
                return ann_base(non_none[0])
            return None, None
        if head in ("list", "List", "Sequence", "Iterable", "Iterator", "QuerySet", "set", "Set", "tuple", "Tuple",
                    "Generator", "AsyncIterator", "AsyncGenerator"):
            inner = sl.elts[0] if isinstance(sl, ast.Tuple) else sl
            b, _ = ann_base(inner)
            return b, "list"
        # `Box[Engine]` / `Repo[B]`: keep the subscript so ann_type / infer can bind the argument (#232)
        return e, None
    return e, None


def is_nullable_ann(e) -> bool:
    if isinstance(e, ast.Constant) and isinstance(e.value, str):
        try:
            e = ast.parse(e.value, mode="eval").body
        except SyntaxError:
            return False
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.BitOr):
        return any(isinstance(s, ast.Constant) and s.value is None for s in (e.left, e.right)) or \
            is_nullable_ann(e.left) or is_nullable_ann(e.right)
    if isinstance(e, ast.Subscript):
        head = (dotted(e.value) or "").split(".")[-1]
        if head == "Optional":
            return True
        if head == "Union":
            sl = e.slice
            return isinstance(sl, ast.Tuple) and any(isinstance(x, ast.Constant) and x.value is None for x in sl.elts)
        if head == "Annotated":
            sl = e.slice
            return is_nullable_ann(sl.elts[0] if isinstance(sl, ast.Tuple) else sl)
    return False


def ann_text(e) -> str | None:
    if e is None:
        return None
    try:
        return ast.unparse(e)
    except Exception:
        return None


# --------------------------------------------------------------------------- program

class PyProgram:
    def __init__(self, project: Project):
        self.project = project
        self.root = project.root
        self.modules: dict[str, ModInfo] = {}     # canonical name -> ModInfo
        self.alias: dict[str, ModInfo] = {}       # every importable name -> ModInfo
        self.by_file: dict[str, ModInfo] = {}
        self.classes: dict[str, ClassInfo] = {}   # qual -> ClassInfo
        self.funcs: dict[str, FuncInfo] = {}      # qual -> FuncInfo (functions + methods)
        self.method_index: dict[str, list[FuncInfo]] = {}
        self._elements_active: set = set()        # (id(expr), mode) being followed by elements(): cycle guard
        self._collection_steps: int | None = None  # steps left for the call site dispatch_targets is resolving
        # (id(call.func), id(target method)) -> receiver class ids of a call landing on a method the receiver's class
        # inherits (`b.run()` with b a B, run defined in Base): edge attrs.recv, so `impact B.run` keeps only calls on
        # receivers that can be a B
        self.recv: dict[tuple[int, int], list[str]] = {}
        self._returns: dict = {}                  # id(FuncInfo) -> [(return expr, ctx)]
        self.parse_errors: list[dict] = []
        self.attr_rules: list[Callable] = []      # (prog, base_type, attr, ctx) -> type | None
        self.call_rules: list[Callable] = []      # (prog, call, func_type, ctx) -> type | None
        self._var_cache: dict[int, dict] = {}
        self._infer_depth = 0
        # #78: attribute types are memoised per (class, attr); an attribute whose type is being inferred further up
        # the stack is unknown (a cycle: `self.a = self.b.x` / `self.b = self.a.y`), and one top-level inference gets
        # a work budget, so chains of fluent / self-referencing attributes cannot explore exponentially
        self._attr_memo: dict[tuple, object] = {}
        self._attr_busy: set[tuple] = set()
        self._cuts = 0
        self._work = 0
        self.infer_stats = {"attr_cycles": 0, "budget_exhausted": 0}

    # ---- loading
    def source_roots(self) -> list[Path]:
        """Directories whose contents are importable by top-level name (after load())."""
        plan = getattr(self, "root_plan", None)
        if plan is None:
            return [self.root]
        return [self.root / r.path if r.path else self.root for r in plan.roots.values()]

    def configured_roots(self) -> tuple[list[str] | None, str]:
        """(roots, origin): `--python-root` beats `python.source_roots` in .cg.yaml; (None, "detected") otherwise."""
        opts = self.project.options
        if opts.get("python_roots"):
            return list(opts["python_roots"]), "flag"
        cfg = ((opts.get("config") or {}).get("python") or {}).get("source_roots")
        if cfg:
            return list(cfg), "configured"
        return None, "detected"

    def files(self) -> list[str]:
        out = []
        self.path_rules = rules = path_rules(self.project, "python")
        for dp, dns, fns in os.walk(self.root):
            rd = rel_dir(self.root, dp)
            dns[:] = rules.prune(rd, dns, dot=True)
            for fn in sorted(fns):
                if fn.endswith(".py"):
                    p = os.path.join(dp, fn)
                    rel = f"{rd}/{fn}" if rd else fn
                    if keep_file(p) and not rules.excluded(rel):
                        out.append(rel)
        return out

    def load(self, skip_migrations=True) -> dict:
        files = self.files()
        n_skipped = 0
        # per-file outcome for coverage (cg_code_graph/coverage.py): which discovered files did not become graph nodes, and why
        self.file_report = rep = {"seen": files, "parse_failed": [], "skipped_oversize": [], "excluded": [], "unmapped": [],
                                  "syntax_errors": {}}
        parsed: dict[str, tuple] = {}
        jobs_in = [(str(self.root), rel, skip_migrations) for rel in files]
        recs = map_ordered(_parse_python_file, jobs_in)
        if parallel_enabled(len(jobs_in)):
            gc.collect()
        for rec in recs:
            rel = rec["rel"]
            kind = rec["kind"]
            if kind == "excluded":
                n_skipped += 1
                rep["excluded"].append(rel)
                continue
            if kind == "oversize":
                n_skipped += 1
                rep["skipped_oversize"].append(rel)
                continue
            if kind == "error":
                self.parse_errors.append({"file": rel, "error": rec["error"], "line": rec.get("line")})
                rep["parse_failed"].append(rel)
                ln = rec.get("line")
                end = rec.get("end_line") or ln
                rep["syntax_errors"][rel] = [[ln, end]] if isinstance(ln, int) and ln > 0 else []
                continue
            tree = rec["tree"]
            parsed[rel] = (tree, _import_nodes(tree))
        configured, origin = self.configured_roots()
        # every discovered file shapes the layout (a namespace package may only hold files that failed to parse)
        plan = RootPlan(self.root, files, import_names(v[1] for v in parsed.values()), configured, origin,
                        skip_dirs=self.path_rules.names)
        self.root_plan = plan
        names, unmapped = plan.assign()
        extra = scripts_tests_run(self.root, files, parsed)
        need = [f for f in extra if f in unmapped]
        if need:
            for f in need:
                parent = str(PurePosixPath(f).parent)
                parent = "" if parent == "." else parent
                plan._add(parent, "detected", "script a test runs")
            names, unmapped = plan.assign()
        owners: dict = {}
        for rel in unmapped:
            if rel in parsed:
                rep["unmapped"].append(rel)  # no importable module path (directory name not an identifier, outside the source roots, name taken)
        for rel, (tree, imps) in parsed.items():
            if rel not in names:
                continue
            name, is_pkg, _, root = names[rel]
            m = ModInfo(name=name, file=rel, tree=tree, is_pkg=is_pkg, import_nodes=imps)
            self.modules[name] = m
            self.by_file[rel] = m
            self.alias[name] = m
            if root is not None:
                owners[root.key] = owners.get(root.key, 0) + 1
        for rel, (name, _, aliases, _) in names.items():   # other importable names, after every canonical one
            m = self.by_file.get(rel)
            for nm in aliases if m else ():
                self.alias.setdefault(nm, m)
        self.roots_report = plan.report(owners)
        for m in self.modules.values():
            self._collect(m)
        return {"files": len(files), "parsed": len(self.modules), "skipped": n_skipped, "parse_errors": len(self.parse_errors)}

    def _collect(self, m: ModInfo) -> None:
        for st in m.tree.body:
            self._collect_stmt(m, st, top=True)
        top = {id(st) for st in m.tree.body}
        for st in m.import_nodes:
            if id(st) not in top:
                self._import(m, st, local_only=True)

    def _collect_stmt(self, m: ModInfo, st, top: bool):
        if isinstance(st, (ast.Import, ast.ImportFrom)):
            self._import(m, st)
        elif isinstance(st, ast.ClassDef):
            c = self._class(m, st, None)
            m.classes[st.name] = c
        elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            f = FuncInfo(st.name, f"{m.name}.{st.name}", m, st, decorators=st.decorator_list)
            m.funcs[st.name] = f
            self.funcs[f.qual] = f
        elif isinstance(st, ast.Assign):
            for t in st.targets:
                for nm in self._target_names(t):
                    m.vars.setdefault(nm, []).append((st.value, st.lineno, None))
        elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
            m.vars.setdefault(st.target.id, []).append((st.value, st.lineno, st.annotation))
        elif isinstance(st, (ast.If, ast.Try, ast.With)) or (hasattr(ast, "TryStar") and isinstance(st, getattr(ast, "TryStar"))):
            for sub in ast.iter_child_nodes(st):
                if isinstance(sub, ast.stmt):
                    self._collect_stmt(m, sub, top)
                elif isinstance(sub, ast.ExceptHandler):
                    for s2 in sub.body:
                        self._collect_stmt(m, s2, top)

    @staticmethod
    def _target_names(t) -> list[str]:
        if isinstance(t, ast.Name):
            return [t.id]
        if isinstance(t, (ast.Tuple, ast.List)):
            return [n for e in t.elts for n in PyProgram._target_names(e)]
        return []

    def _class(self, m: ModInfo, node: ast.ClassDef, outer: ClassInfo | None) -> ClassInfo:
        qual = f"{outer.qual}.{node.name}" if outer else f"{m.name}.{node.name}"
        c = ClassInfo(node.name, qual, m, node, bases=list(node.bases), decorators=node.decorator_list, outer=outer)
        self.classes[qual] = c
        m.all_classes.append(c)
        for st in node.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                f = FuncInfo(st.name, f"{qual}.{st.name}", m, st, cls=c, kind="method", decorators=st.decorator_list)
                c.methods[st.name] = f
                self.funcs[f.qual] = f
                self.method_index.setdefault(st.name, []).append(f)
                for sub in walk_body(st):
                    if isinstance(sub, (ast.Assign, ast.AnnAssign)):
                        tg = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                        for t in tg:
                            if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                                c.self_attrs.setdefault(t.attr, []).append(
                                    (sub.value, getattr(sub, "annotation", None), f))
                                c.self_attr_lines.setdefault(t.attr, sub.lineno)
            elif isinstance(st, ast.ClassDef):
                if st.name in ("Meta", "Config", "Media", "Params", "Input", "Output"):
                    c.inner[st.name] = st
                ic = self._class(m, st, c)
                c.attrs.setdefault(st.name, (None, st.lineno, None))
                c.inner.setdefault(st.name, st)
                c.inner_infos = getattr(c, "inner_infos", {})
                c.inner_infos[st.name] = ic
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    for nm in self._target_names(t):
                        c.attrs[nm] = (st.value, st.lineno, None)
            elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                c.attrs[st.target.id] = (st.value, st.lineno, st.annotation)
        return c

    def _import(self, m: ModInfo, st, local_only=False):
        target = m.imports
        if isinstance(st, ast.Import):
            for a in st.names:
                if a.asname:
                    target.setdefault(a.asname, ("mod", a.name)) if local_only else target.__setitem__(a.asname, ("mod", a.name))
                else:
                    head = a.name.split(".")[0]
                    if not local_only or head not in target:
                        target[head] = ("modprefix", head)
        else:
            base = self._abs_from(m, st.module, st.level)
            if base is None:
                return
            for a in st.names:
                if a.name == "*":
                    if base not in m.star:
                        m.star.append(base)
                    continue
                nm = a.asname or a.name
                if local_only and nm in target:
                    continue
                target[nm] = ("sym", base, a.name)

    def _abs_from(self, m: ModInfo, mod: str | None, level: int) -> str | None:
        if not level:
            return mod
        pkg = m.package.split(".") if m.package else []
        if level > 1:
            pkg = pkg[:len(pkg) - (level - 1)] if level - 1 <= len(pkg) else []
        base = ".".join(pkg)
        if mod:
            base = f"{base}.{mod}" if base else mod
        return base

    # ---- symbol resolution
    def module(self, name: str) -> ModInfo | None:
        return self.alias.get(name)

    def lookup(self, modname: str, name: str, depth=0):
        """Resolve `name` in module `modname`. Returns a type tuple: ("type", ClassInfo) | ("func", FuncInfo) |
        ("mod", ModInfo) | ("var", ModInfo, name) | ("ext", dotted) | None."""
        if depth > 8:
            return None
        m = self.module(modname)
        if m is None:
            sub = self.module(f"{modname}.{name}")
            if sub:
                return ("mod", sub)
            return ("ext", f"{modname}.{name}")
        if name in m.classes:
            return ("type", m.classes[name])
        if name in m.funcs:
            return ("func", m.funcs[name])
        if name in m.imports:
            return self._resolve_import(m.imports[name], depth + 1)
        if name in m.vars:
            return ("var", m, name)
        sub = self.module(f"{m.name}.{name}")
        if sub:
            return ("mod", sub)
        for s in m.star:
            r = self.lookup(s, name, depth + 1)
            if r and not (r[0] == "ext" and self.module(s) is not None):
                return r
        return None

    def _resolve_import(self, imp, depth=0):
        if imp[0] == "mod":
            m = self.module(imp[1])
            return ("mod", m) if m else ("ext", imp[1])
        if imp[0] == "modprefix":
            m = self.module(imp[1])
            return ("mod", m) if m else ("ext", imp[1])
        _, base, name = imp
        sub = self.module(f"{base}.{name}")
        if sub and (self.module(base) is None or name not in self.module(base).classes and name not in self.module(base).funcs):
            return ("mod", sub)
        return self.lookup(base, name, depth)

    def resolve_name(self, m: ModInfo, name: str):
        if name in m.classes:
            return ("type", m.classes[name])
        if name in m.funcs:
            return ("func", m.funcs[name])
        if name in m.imports:
            return self._resolve_import(m.imports[name])
        if name in m.vars:
            return ("var", m, name)
        for s in m.star:
            r = self.lookup(s, name)
            if r:
                return r
        if name in BUILTINS:
            return ("ext", f"builtins.{name}")
        return None

    def member(self, t, attr: str, ctx=None):
        """Type of `<t>.attr`."""
        if t is None:
            return None
        for rule in self.attr_rules:
            r = rule(self, t, attr, ctx)
            if r is not None:
                return r
        k = t[0]
        if k == "mod":
            return self.lookup(t[1].name, attr)
        if k == "ext":
            sub = self.module(f"{t[1]}.{attr}")
            return ("mod", sub) if sub else ("ext", f"{t[1]}.{attr}")
        if k == "var":
            return self.member(self.var_type(t[1], t[2]), attr, ctx)
        if k in ("type", "inst"):
            c = t[1]
            f = self.find_method(c, attr)
            if f:
                return ("bound", f, t)
            v = self.class_attr(c, attr)
            if v is not None:
                return v
            if k == "inst":
                sa = self.self_attr_type(c, attr)
                if sa is not None:
                    return sa
        return None

    def clear_memo(self) -> None:
        """Forget memoised attribute types (framework hooks registered after load() can change them)."""
        self._attr_memo.clear()

    def _memo_attr(self, kind: str, fn, c: ClassInfo, attr: str, depth: int):
        key = (kind, id(c), attr)
        if key in self._attr_memo:
            return self._attr_memo[key]
        if key in self._attr_busy:
            self._cuts += 1
            self.infer_stats["attr_cycles"] += 1
            return None
        self._attr_busy.add(key)
        cuts = self._cuts
        try:
            r = fn(c, attr, depth)
        finally:
            self._attr_busy.discard(key)
        if self._cuts == cuts and self._work <= INFER_BUDGET:   # complete answer: no cycle cut, no budget stop
            self._attr_memo[key] = r
        return r

    def class_attr(self, c: ClassInfo, attr: str, depth=0):
        return self._memo_attr("c", self._class_attr, c, attr, depth)

    def self_attr_type(self, c: ClassInfo, attr: str, depth=0):
        return self._memo_attr("s", self._self_attr_type, c, attr, depth)

    def _class_attr(self, c: ClassInfo, attr: str, depth=0):
        if depth > 10:
            return None
        if attr in c.attrs:
            val, _, ann = c.attrs[attr]
            if hasattr(c, "inner_infos") and attr in c.inner_infos:
                return ("type", c.inner_infos[attr])
            if ann is not None:
                t = self.ann_type(c.module, ann)
                if t:
                    return t
            if val is not None:
                return self.infer(val, Ctx(c.module, None, c))
            return None
        for b in self.bases(c):
            if b[0] == "type":
                r = self.class_attr(b[1], attr, depth + 1)
                if r is not None:
                    return r
        return None

    def _self_attr_type(self, c: ClassInfo, attr: str, depth=0):
        if depth > 10:
            return None
        for val, ann, f in c.self_attrs.get(attr, []):
            if ann is not None:
                t = self.ann_type(c.module, ann)
                if t:
                    return t
            if val is not None:
                t = self.infer(val, Ctx(c.module, f, c))
                if t:
                    return t
        for b in self.bases(c):
            if b[0] == "type":
                r = self.self_attr_type(b[1], attr, depth + 1)
                if r is not None:
                    return r
        return None

    def bases(self, c: ClassInfo) -> list:
        cached = getattr(c, "_bases", None)
        if cached is not None:
            return cached
        c._bases = []
        out = []
        for b in c.bases:
            if isinstance(b, ast.Subscript):  # Generic[...] / Model[T]
                b = b.value
            t = self.infer(b, Ctx(c.module, None, c.outer))
            if t and t[0] == "var":
                t = self.var_type(t[1], t[2])
            if t:
                out.append(t)
        c._bases = out
        return out

    def mro(self, c: ClassInfo, depth=0) -> list:
        """Local classes and external dotted names in (approximate) MRO order."""
        out, seen = [], set()

        def rec(x, d):
            if d > 15:
                return
            for b in self.bases(x):
                key = b[1].qual if b[0] == "type" else str(b[1])
                if key in seen:
                    continue
                seen.add(key)
                out.append(b)
                if b[0] == "type":
                    rec(b[1], d + 1)
        rec(c, 0)
        return out

    def ext_bases(self, c: ClassInfo) -> set[str]:
        return {b[1] for b in self.mro(c) if b[0] == "ext"}

    def lineage(self, c: ClassInfo) -> list[str]:
        """Dotted names of the class's ancestors: external bases plus local ancestor quals (so indexing a
        framework's own source, where `ninja.Router` is a local class, still recognises its subclasses)."""
        cached = getattr(c, "_lineage", None)
        if cached is None:
            cached = [b[1] if b[0] == "ext" else b[1].qual for b in self.mro(c) if b[0] in ("ext", "type")]
            c._lineage = cached
        return cached

    def subclass_of(self, c: ClassInfo, *names: str, include_self: bool = False) -> bool:
        """True when an ancestor's dotted name equals / ends with one of `names` (e.g. 'models.Model', 'Schema')."""
        cands = self.lineage(c) + ([c.qual] if include_self else [])
        for b in cands:
            for n in names:
                if b == n or b.endswith("." + n):
                    return True
        return False

    def find_method(self, c: ClassInfo, name: str, depth=0) -> FuncInfo | None:
        if name in c.methods:
            return c.methods[name]
        if depth > 15:
            return None
        for b in self.bases(c):
            if b[0] == "type":
                r = self.find_method(b[1], name, depth + 1)
                if r:
                    return r
        return None

    def var_type(self, m: ModInfo, name: str):
        key = (id(m), name)
        if key in self._var_cache:
            return self._var_cache[key]
        self._var_cache[key] = None
        t = None
        for val, _, ann in m.vars.get(name, []):
            if ann is not None:
                t = self.ann_type(m, ann)
            if t is None and val is not None:
                t = self.infer(val, Ctx(m, None, None))
            if t:
                break
        self._var_cache[key] = t
        return t

    def var_value(self, m: ModInfo, name: str):
        vs = m.vars.get(name) or []
        return vs[-1][0] if vs else None

    def _ann_expr(self, ann):
        if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
            try:
                return ast.parse(ann.value, mode="eval").body
            except SyntaxError:
                return None
        return ann

    def _is_self_ann(self, ann) -> bool:
        e = self._ann_expr(ann)
        if isinstance(e, ast.Name) and e.id == "Self":
            return True
        return isinstance(e, ast.Attribute) and e.attr == "Self"

    def _slice_elts(self, sl) -> list:
        return list(sl.elts) if isinstance(sl, ast.Tuple) else [sl]

    def _param_args(self, sl, ctx: "Ctx") -> list:
        args = []
        for x in self._slice_elts(sl):
            t = self.infer(x, ctx)
            if t and t[0] == "type":
                args.append(("inst", t[1]))
            elif t and t[0] in ("inst", "einst"):
                args.append(t)
            else:
                args.append(None)
        return args

    def _tparams(self, c: ClassInfo) -> list[str]:
        if c.tparams:
            return c.tparams
        names = []
        for b in c.bases:
            e = b.value if isinstance(b, ast.Subscript) else None
            if e is None:
                continue
            head = (dotted(e) or "").split(".")[-1]
            if head not in ("Generic", "Protocol"):
                continue
            for x in self._slice_elts(b.slice):
                if isinstance(x, ast.Name):
                    names.append(x.id)
        c.tparams = names
        return names

    def _recv_args(self, recv) -> list:
        return list(recv[2]) if recv and len(recv) > 2 and recv[2] else []

    def method_ret(self, f: "FuncInfo", recv=None):
        """Declared return type of a method, with `Self` and `Generic[T]` substitution (#232)."""
        ann = f.node.returns
        recv_cls = None
        if recv and recv[0] in ("inst", "type") and isinstance(recv[1], ClassInfo):
            recv_cls = recv[1]
        elif f.cls is not None:
            recv_cls = f.cls
        if ann is not None and self._is_self_ann(ann) and recv_cls is not None:
            return ("inst", recv_cls)
        if ann is None:
            return self.returned_instance(f)
        e = self._ann_expr(ann)
        tparams = self._tparams(f.cls) if f.cls is not None else []
        if isinstance(e, ast.Name) and e.id in tparams:
            args = self._recv_args(recv)
            # subclass of Box[Engine]: read Generic args from the subclass bases when the receiver has none
            if not args and recv_cls is not None and f.cls is not None and recv_cls is not f.cls:
                args = self._inherited_args(recv_cls, f.cls)
            i = tparams.index(e.id)
            if i < len(args) and args[i] is not None:
                return args[i]
            return None
        t = self.ann_type(f.module, ann)
        return t

    def _inherited_args(self, rc: ClassInfo, owner: ClassInfo) -> list:
        for b in rc.bases:
            if isinstance(b, ast.Subscript):
                bt = self.infer(b.value, Ctx(rc.module, None, rc.outer))
                if bt and bt[0] == "type" and bt[1] is owner:
                    return self._param_args(b.slice, Ctx(rc.module, None, rc.outer))
            bt = self.infer(b.value if isinstance(b, ast.Subscript) else b, Ctx(rc.module, None, rc.outer))
            if bt and bt[0] == "type":
                got = self._inherited_args(bt[1], owner)
                if got:
                    return got
        return []

    def ann_type(self, m: ModInfo, ann):
        e, cont = ann_base(ann)
        if e is None:
            return None
        ctx = Ctx(m, None, None)
        t = self.infer(e, ctx)
        if t and t[0] == "type":
            t = ("inst", t[1], t[2] if len(t) > 2 else [])
        elif t and t[0] == "ext":
            t = ("einst", t[1])
        elif t and t[0] == "inst":
            pass
        else:
            return None
        return ("list", t) if cont == "list" else t

    # ---- inference
    def local_vars(self, ctx: "Ctx") -> dict:
        """name -> list of (value ast | None, annotation ast | None, kind) for the current def."""
        f = ctx.func
        if f is None:
            return {}
        key = id(f.node)
        if key in self._var_cache:
            return self._var_cache[key]
        lv: dict[str, list] = {}
        args = f.node.args
        allargs = list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)
        for i, a in enumerate(allargs):
            lv.setdefault(a.arg, []).append((None, a.annotation, "param"))
        for sub in walk_body(f.node):
            if isinstance(sub, ast.Assign):
                for t in sub.targets:
                    if isinstance(t, ast.Name):
                        lv.setdefault(t.id, []).append((sub.value, None, "assign"))
                    elif isinstance(t, ast.Tuple) and isinstance(sub.value, ast.Call):
                        for i, el in enumerate(t.elts):
                            if isinstance(el, ast.Name):
                                lv.setdefault(el.id, []).append((sub.value, None, f"unpack{i}"))
            elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                lv.setdefault(sub.target.id, []).append((sub.value, sub.annotation, "assign"))
            elif isinstance(sub, (ast.For, ast.AsyncFor, ast.comprehension)) and isinstance(sub.target, ast.Name):
                lv.setdefault(sub.target.id, []).append((sub.iter, None, "iter"))
            elif isinstance(sub, (ast.For, ast.AsyncFor, ast.comprehension)) and isinstance(sub.target, ast.Tuple):
                for i, el in enumerate(sub.target.elts):   # for name, fn in TABLE / TABLE.items()
                    if isinstance(el, ast.Name):
                        lv.setdefault(el.id, []).append((sub.iter, None, f"iterunpack{i}"))
            elif isinstance(sub, (ast.With, ast.AsyncWith)):
                for it in sub.items:
                    if isinstance(it.optional_vars, ast.Name):
                        lv.setdefault(it.optional_vars.id, []).append((it.context_expr, None, "with"))
            elif isinstance(sub, ast.NamedExpr) and isinstance(sub.target, ast.Name):
                lv.setdefault(sub.target.id, []).append((sub.value, None, "assign"))
        self._var_cache[key] = lv
        return lv

    def func_imports(self, f: FuncInfo) -> dict:
        """Names bound by import statements inside a def (incl. its nested defs): local name -> import tuple."""
        cached = getattr(f, "_imports", None)
        if cached is not None:
            return cached
        out: dict = {}
        m = f.module
        local = getattr(m, "_local_imports", None)
        if local is None:
            top = {id(st) for st in m.tree.body}
            local = m._local_imports = [st for st in m.import_nodes if id(st) not in top]
        lo, hi = f.node.lineno, getattr(f.node, "end_lineno", None) or f.node.lineno
        for sub in local:
            if not lo <= sub.lineno <= hi:
                continue
            if isinstance(sub, ast.Import):
                for a in sub.names:
                    if a.asname:
                        out[a.asname] = ("mod", a.name)
                    else:
                        out.setdefault(a.name.split(".")[0], ("modprefix", a.name.split(".")[0]))
            elif isinstance(sub, ast.ImportFrom):
                base = self._abs_from(f.module, sub.module, sub.level)
                if base is None:
                    continue
                for a in sub.names:
                    if a.name != "*":
                        out[a.asname or a.name] = ("sym", base, a.name)
        f._imports = out
        return out

    def infer(self, e, ctx: "Ctx"):
        if e is None or self._infer_depth > 40:
            return None
        if self._infer_depth == 0:
            self._work = 0
        self._work += 1
        if self._work > INFER_BUDGET:
            if self._work == INFER_BUDGET + 1:
                self.infer_stats["budget_exhausted"] += 1
            return None
        self._infer_depth += 1
        try:
            return self._infer(e, ctx)
        finally:
            self._infer_depth -= 1

    def _infer(self, e, ctx: "Ctx"):
        if isinstance(e, ast.Name):
            n = e.id
            if ctx.func is not None:
                if n == "self" and ctx.cls is not None:
                    return ("inst", ctx.cls)
                if n == "cls" and ctx.cls is not None:
                    return ("type", ctx.cls)
                lv = self.local_vars(ctx)
                if n in lv:
                    key = (id(ctx.func.node), n)
                    if key in ctx.visiting:
                        return None
                    ctx.visiting.add(key)
                    try:
                        for val, ann, kind in lv[n]:
                            t = None
                            if ann is not None:
                                t = self.ann_type(ctx.mod, ann)
                            if t is None and val is not None and not kind.startswith("iterunpack"):
                                t = self.infer(val, ctx)
                                if t is not None and kind == "iter":
                                    t = t[1] if t[0] == "list" else self.iter_type(t)
                                elif t is not None and kind.startswith("unpack"):
                                    t = self.unpack_type(t, int(kind[6:]))
                            if t is not None:
                                return t
                    finally:
                        ctx.visiting.discard(key)
                    return None
                li = self.func_imports(ctx.func)
                if n in li:   # `from . import routes as R` inside this def: the def's own binding, not another def's
                    return self._resolve_import(li[n])
            if ctx.cls is not None and ctx.func is None and n in ctx.cls.attrs:
                return self.class_attr(ctx.cls, n)
            if ctx.cls is not None and ctx.func is None and n in ctx.cls.methods:   # class body: `TABLE = {"go": start}`
                return ("func", ctx.cls.methods[n])
            r = self.resolve_name(ctx.mod, n)
            if r and r[0] == "var":
                vt = self.var_type(r[1], r[2])
                return vt if vt is not None else r
            return r
        if isinstance(e, ast.Attribute):
            base = self.infer(e.value, ctx)
            return self.member(base, e.attr, ctx)
        if isinstance(e, ast.Call):
            ft = self.infer(e.func, ctx)
            for rule in self.call_rules:
                r = rule(self, e, ft, ctx)
                if r is not None:
                    return r
            if ft is None:
                if isinstance(e.func, ast.Name) and e.func.id == "super" and ctx.cls is not None:
                    return ("super", ctx.cls)
                return None
            k = ft[0]
            if k == "type":
                args = ft[2] if len(ft) > 2 else []
                if not args and isinstance(e.func, ast.Subscript):
                    args = self._param_args(e.func.slice, ctx)
                return ("inst", ft[1], args) if args else ("inst", ft[1])
            if k == "ext":
                return ("einst", ft[1])
            if k in ("func", "bound"):
                f = ft[1]
                recv = ft[2] if ft[0] == "bound" else None
                t = self.method_ret(f, recv)
                if t:
                    return t
                if ft[0] == "bound" and isinstance(f.node, ast.FunctionDef) and any(
                        dotted(d) == "classmethod" for d in f.decorators):
                    return ("inst", ft[2][1]) if f.name in ("create", "build", "from_dict", "new") else None
                return None
            return None
        if isinstance(e, ast.Await):
            return self.infer(e.value, ctx)
        if isinstance(e, (ast.List, ast.ListComp)) and isinstance(e, ast.ListComp):
            t = self.infer(e.elt, ctx)
            return ("list", t) if t else None
        if isinstance(e, ast.Subscript):
            t = self.infer(e.value, ctx)
            if t and t[0] == "list":
                return t[1]
            if t and t[0] == "qs":
                return ("inst", t[1]) if not isinstance(e.slice, ast.Slice) else t
            if t and t[0] == "type" and not isinstance(e.slice, ast.Slice):
                return ("type", t[1], self._param_args(e.slice, ctx))
            return None
        if isinstance(e, ast.IfExp):
            return self.infer(e.body, ctx) or self.infer(e.orelse, ctx)
        if isinstance(e, ast.BoolOp):
            for v in e.values:
                t = self.infer(v, ctx)
                if t:
                    return t
        return None

    def iter_type(self, t):
        if t and t[0] == "qs":
            return ("inst", t[1])
        return None

    def unpack_type(self, t, i):
        if t and t[0] == "tuple":
            return t[1][i] if i < len(t[1]) else None
        return None

    # ---- call resolution
    def resolve_call(self, call: ast.Call, ctx: "Ctx"):
        """-> list of (target FuncInfo|ClassInfo, confidence, via)"""
        fn = call.func
        out = []
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Call) and isinstance(fn.value.func, ast.Name) \
                and fn.value.func.id == "super" and ctx.cls is not None:
            for b in self.bases(ctx.cls):
                if b[0] == "type":
                    f = self.find_method(b[1], fn.attr)
                    if f:
                        return [(f, EXACT, "super")]
            return []
        # sync_to_async(f)(...), database_sync_to_async(f)(...), async_to_sync(f)(...): calls f
        if isinstance(fn, ast.Call) and fn.args and (
                (isinstance(fn.func, ast.Name) and fn.func.id in ASYNC_WRAPPERS) or
                (isinstance(fn.func, ast.Attribute) and fn.func.attr in ASYNC_WRAPPERS)) \
                and not isinstance(fn.args[0], ast.Lambda):
            inner = ast.Call(func=fn.args[0], args=call.args, keywords=call.keywords)
            ast.copy_location(inner, call)
            return [(tgt, conf, via or "async_wrapper") for tgt, conf, via in self.resolve_call(inner, ctx)]
        t = self.infer(fn, ctx)
        if t is not None:
            if t[0] == "func":
                return [(t[1], EXACT, None)]
            if t[0] == "bound":
                recv = t[2]
                conf = EXACT if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and \
                    fn.value.id in ("self", "cls") else RESOLVED
                if isinstance(fn, ast.Attribute):
                    vt = self.infer(fn.value, ctx)
                    if vt and vt[0] == "type" and isinstance(fn.value, (ast.Name, ast.Attribute)):
                        conf = EXACT
                out.append((t[1], conf, None))
                if recv[0] in ("inst", "type") and isinstance(recv[1], ClassInfo) and t[1].cls is not None \
                        and recv[1] is not t[1].cls:
                    self.recv[(id(fn), id(t[1]))] = [recv[1].id]
                # dispatch to overrides in subclasses (self.m() in a base class)
                if recv[0] == "inst" and isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "self":
                    for sub in self.subclasses(recv[1]):
                        if fn.attr in sub.methods:
                            out.append((sub.methods[fn.attr], RESOLVED, "override"))
                return out
            if t[0] == "type":
                return [(t[1], EXACT, "instantiate")]
            return []
        if isinstance(fn, (ast.Name, ast.Attribute, ast.Subscript, ast.Call)):
            out = self.dispatch_targets(fn, ctx)
            if out:
                return out
        if isinstance(fn, ast.Attribute):
            cands = self.method_index.get(fn.attr) or []
            if len(cands) == 1 and fn.attr not in STOP_METHODS and not fn.attr.startswith("__"):
                vt = self.infer(fn.value, ctx)
                if vt is None:
                    return [(cands[0], HEURISTIC, "unique-method-name")]
        return []

    # ---- calls through a collection (dispatch tables, plugin lists, callback registries)
    def dispatch_targets(self, fn, ctx: "Ctx") -> list:
        """Callee drawn from a collection of known functions / classes / instances: `for check in CHECKS: check(x)`,
        `HANDLERS[kind](x)`, `HANDLERS.get(kind)(x)`, `for p in PLUGINS: p.index()`. -> [(target, RESOLVED, "collection")]
        Following the collection back to its literals takes at most COLLECTION_STEPS steps per call site."""
        if self._collection_steps is None:
            self._collection_steps = COLLECTION_STEPS
            try:
                return self.dispatch_targets(fn, ctx)
            finally:
                self._collection_steps = None
        out, seen = [], set()

        def add(tgt):
            if tgt is not None and id(tgt) not in seen:
                seen.add(id(tgt))
                out.append((tgt, RESOLVED, "collection"))
        if isinstance(fn, ast.Attribute):
            if isinstance(fn.value, ast.Name) and fn.value.id in ("self", "cls"):
                return []
            for e, ectx in self.drawn_from(fn.value, ctx):
                t = self.infer(e, ectx)
                if t and t[0] in ("inst", "type"):
                    m = self.find_method(t[1], fn.attr)
                    add(m)
                    if m is not None and m.cls is not None and isinstance(t[1], ClassInfo):
                        rs = self.recv.setdefault((id(fn), id(m)), [])
                        if t[1].id not in rs:
                            rs.append(t[1].id)
            return out
        from .refs import is_property
        for e, ectx in self.drawn_from(fn, ctx):
            t = self.infer(e, ectx)
            if t and t[0] in ("func", "bound") and not (t[0] == "bound" and is_property(t[1])):
                add(t[1])
            elif t and t[0] == "type":
                add(t[1])
        return out

    def drawn_from(self, e, ctx: "Ctx", depth=0) -> list:
        """Element expressions `e` may hold when it is taken out of a collection: a loop variable over it, an item
        lookup (`T[k]`, `T.get(k)`) or a local assigned from one. [] when `e` is not drawn from a known collection."""
        if depth > 4:
            return []
        if isinstance(e, ast.Subscript) and not isinstance(e.slice, ast.Slice):
            return self.elements(e.value, ctx, "values")
        if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr in ("get", "pop", "setdefault") \
                and e.args:
            out = self.elements(e.func.value, ctx, "values")
            if out and len(e.args) > 1:
                out = out + [(e.args[1], ctx)]
            return out
        if not isinstance(e, ast.Name) or ctx.func is None:
            return []
        lv = self.local_vars(ctx)
        out = []
        for val, _ann, kind in lv.get(e.id, ()):
            if val is None:
                continue
            if kind == "iter":
                out += self.elements(val, ctx, "iter")
            elif kind.startswith("iterunpack"):
                i = int(kind[10:])
                if isinstance(val, ast.Call) and isinstance(val.func, ast.Attribute) and val.func.attr == "items" \
                        and not val.args:
                    out += self.elements(val.func.value, ctx, "keys" if i == 0 else "values")
                    continue
                for x, xctx in self.elements(val, ctx, "iter"):
                    if isinstance(x, (ast.Tuple, ast.List)) and i < len(x.elts):
                        out.append((x.elts[i], xctx))
            elif kind == "assign":
                out += self.drawn_from(val, ctx, depth + 1)
        return out

    def elements(self, e, ctx: "Ctx", mode="iter", depth=0) -> list:
        """(expr, ctx) for each element of collection `e`: list / tuple / set / dict literals (mode iter|keys -> dict
        keys, values -> dict values) behind names, module constants, class attributes, `*spread`, `+`,
        list()/tuple()/sorted(), `copy.copy()` / `copy.deepcopy()`, filtering comprehensions, the return value of a
        project function and a constant key of a dict / tuple it returns (`setup()["plugins"]`); module-level
        `.append()` / `.extend()` / `[k] = v` / `.update()` / `.add()` count too. Each hop (a local name, a copy, a
        filter, a returned value) costs one level of depth; a hop back to an expression already being followed (`x = x
        + [...]`) is a cycle and adds nothing."""
        if e is None or depth > COLLECTION_DEPTH or not self._collection_step():
            return []
        key = (id(e), mode)
        active = self._elements_active
        if key in active:
            return []
        active.add(key)
        try:
            return self._elements(e, ctx, mode, depth)
        finally:
            active.discard(key)

    def _collection_step(self) -> bool:
        """Spend one step of the current call site's budget (unlimited outside dispatch_targets)."""
        if self._collection_steps is None:
            return True
        self._collection_steps -= 1
        return self._collection_steps >= 0

    def _elements(self, e, ctx: "Ctx", mode: str, depth: int) -> list:
        if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
            out = []
            for x in e.elts:
                if isinstance(x, ast.Starred):
                    out += self.elements(x.value, ctx, mode, depth + 1)
                else:
                    out.append((x, ctx))
            return out
        if isinstance(e, ast.Dict):
            out = []
            for k, v in zip(e.keys, e.values):
                if k is None:   # {**OTHER}
                    out += self.elements(v, ctx, mode, depth + 1)
                else:
                    out.append((v if mode == "values" else k, ctx))
            return out
        if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Add, ast.BitOr)):
            return self.elements(e.left, ctx, mode, depth + 1) + self.elements(e.right, ctx, mode, depth + 1)
        if isinstance(e, ast.IfExp):
            return self.elements(e.body, ctx, mode, depth + 1) + self.elements(e.orelse, ctx, mode, depth + 1)
        if isinstance(e, (ast.ListComp, ast.GeneratorExp, ast.SetComp)) and len(e.generators) == 1 \
                and isinstance(e.elt, ast.Name) and isinstance(e.generators[0].target, ast.Name) \
                and e.generators[0].target.id == e.elt.id:
            return self.elements(e.generators[0].iter, ctx, mode, depth + 1)
        if isinstance(e, ast.Call):
            fn = e.func
            if isinstance(fn, ast.Name) and fn.id in ("list", "tuple", "set", "frozenset", "sorted", "reversed") and e.args:
                return self.elements(e.args[0], ctx, mode, depth + 1)
            if isinstance(fn, ast.Name) and fn.id == "dict" and e.args:
                return self.elements(e.args[0], ctx, mode, depth + 1)
            if isinstance(fn, ast.Attribute) and fn.attr in ("values", "keys") and not e.args:
                return self.elements(fn.value, ctx, "values" if fn.attr == "values" else "keys", depth + 1)
            if dotted(fn) in ("itertools.chain", "chain"):
                return [x for a in e.args for x in self.elements(a, ctx, mode, depth + 1)]
            if dotted(fn) in COPY_FUNCS and e.args:     # a copy holds the same kinds of elements
                return self.elements(e.args[0], ctx, mode, depth + 1)
            if isinstance(fn, ast.Attribute) and fn.attr == "copy" and not e.args:      # PLUGINS.copy()
                return self.elements(fn.value, ctx, mode, depth + 1)
            return [x for r, rctx in self.returned(e, ctx) for x in self.elements(r, rctx, mode, depth + 1)]
        if isinstance(e, ast.Subscript) and isinstance(e.slice, ast.Constant):   # plan["plugins"], pair[0]
            out = []
            for d, dctx in self.values_of(e.value, ctx, depth + 1):
                if isinstance(d, ast.Dict):
                    for k, v in zip(d.keys, d.values):
                        if isinstance(k, ast.Constant) and k.value == e.slice.value:
                            out += self.elements(v, dctx, mode, depth + 1)
                elif isinstance(d, (ast.Tuple, ast.List)) and isinstance(e.slice.value, int) \
                        and -len(d.elts) <= e.slice.value < len(d.elts) \
                        and not any(isinstance(x, ast.Starred) for x in d.elts):
                    out += self.elements(d.elts[e.slice.value], dctx, mode, depth + 1)
            return out
        if isinstance(e, ast.Name):
            if ctx.func is not None:
                lv = self.local_vars(ctx)
                if e.id in lv:
                    out = []
                    for val, _ann, kind in lv[e.id]:
                        if kind == "assign" and val is not None:
                            out += self.elements(val, ctx, mode, depth + 1)
                    return out
            r = self.resolve_name(ctx.mod, e.id)
            if r and r[0] == "var":
                return self.module_elements(r[1], r[2], mode, depth)
            return []
        if isinstance(e, ast.Attribute):
            base = self.infer(e.value, ctx)
            if base and base[0] == "mod":
                if e.attr in base[1].vars:
                    return self.module_elements(base[1], e.attr, mode, depth)
                r = self.lookup(base[1].name, e.attr)
                if r and r[0] == "var":
                    return self.module_elements(r[1], r[2], mode, depth)
            elif base and base[0] in ("inst", "type"):
                c = base[1]
                for k in [c] + [b[1] for b in self.mro(c) if b[0] == "type"]:
                    if e.attr in k.attrs and k.attrs[e.attr][0] is not None:
                        return self.elements(k.attrs[e.attr][0], Ctx(k.module, None, k), mode, depth + 1)
            return []
        return []

    def returned_instance(self, f: "FuncInfo"):
        """("inst", C) when every `return` of the unannotated project function f returns an instance of the same
        project class C (`def make(): return B()`; `return None` aside), so `v = make(); v.run()` has a receiver type
        (#96). Not for generators; memoised; a function whose return type is being inferred further up is unknown."""
        key = ("ret", id(f))
        if key in self._attr_memo:
            return self._attr_memo[key]
        if key in self._attr_busy:
            return None
        self._attr_busy.add(key)
        try:
            got, fctx, stack = None, Ctx(f.module, f, f.cls), list(f.node.body)
            while stack:
                n = stack.pop()
                if isinstance(n, (ast.Yield, ast.YieldFrom)):
                    got = False
                    break
                if isinstance(n, ast.Return):
                    v = n.value
                    if v is None or (isinstance(v, ast.Constant) and v.value is None):
                        continue
                    leaves, todo = [], [v]           # both arms of `A() if x else B()` / `a or B()`
                    while todo:
                        x = todo.pop()
                        if isinstance(x, ast.IfExp):
                            todo += [x.body, x.orelse]
                        elif isinstance(x, ast.BoolOp):
                            todo += x.values
                        elif not (isinstance(x, ast.Constant) and x.value is None):
                            leaves.append(x)
                    for x in leaves:
                        t = self.infer(x, fctx)
                        if not t or t[0] != "inst" or not isinstance(t[1], ClassInfo) or (got and got[1] is not t[1]):
                            got = False
                            break
                        got = t
                    if got is False:
                        break
                elif not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                    stack.extend(ast.iter_child_nodes(n))
            r = ("inst", got[1]) if got else None
        finally:
            self._attr_busy.discard(key)
        if self._work <= INFER_BUDGET:
            self._attr_memo[key] = r
        return r

    def returned(self, call, ctx: "Ctx") -> list:
        """(expr, callee ctx) for each `return <expr>` of the project function `call` calls (not a class), so a
        collection a helper builds and returns keeps its elements: `plan = setup(); for p in plan["plugins"]: ...`."""
        t = self.infer(call.func, ctx)
        if not t or t[0] not in ("func", "bound") or not isinstance(t[1], FuncInfo):
            return []
        f = t[1]
        got = self._returns.get(id(f))
        if got is None:
            fctx = Ctx(f.module, f, f.cls)
            got, stack = [], list(f.node.body)
            while stack:
                n = stack.pop()
                if isinstance(n, ast.Return):
                    if n.value is not None:
                        got.append((n.value, fctx))
                elif not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                    stack.extend(ast.iter_child_nodes(n))
            self._returns[id(f)] = got
        return got

    def values_of(self, e, ctx: "Ctx", depth: int) -> list:
        """(expr, ctx) for the values `e` may hold: through local and module names and the returns of a called
        project function; `e` itself otherwise. A value that leads back to itself (recursive helpers) adds nothing."""
        if depth > COLLECTION_DEPTH or not self._collection_step():
            return []
        key = (id(e), "value")
        active = self._elements_active
        if key in active:
            return []
        active.add(key)
        try:
            return self._values_of(e, ctx, depth)
        finally:
            active.discard(key)

    def _values_of(self, e, ctx: "Ctx", depth: int) -> list:
        if isinstance(e, ast.Name):
            if ctx.func is not None:
                lv = self.local_vars(ctx)
                if e.id in lv:
                    return [x for val, _ann, kind in lv[e.id] if kind == "assign" and val is not None
                            for x in self.values_of(val, ctx, depth + 1)]
            r = self.resolve_name(ctx.mod, e.id)
            if r and r[0] == "var":
                mctx = Ctx(r[1], None, None)
                return [x for val, _ln, _ann in r[1].vars.get(r[2], ()) for x in self.values_of(val, mctx, depth + 1)]
            return []
        if isinstance(e, ast.Call):
            return [x for r, rctx in self.returned(e, ctx) for x in self.values_of(r, rctx, depth + 1)]
        return [(e, ctx)]

    def module_elements(self, m: ModInfo, name: str, mode: str, depth: int) -> list:
        mctx = Ctx(m, None, None)
        out = []
        for val, _line, _ann in m.vars.get(name, ()):
            out += self.elements(val, mctx, mode, depth + 1)
        for val, how in self.mutations(m).get(name, ()):
            if how == "item":
                out += [(val, mctx)] if mode == "values" else []
            elif how == "one":
                out.append((val, mctx))
            else:
                out += self.elements(val, mctx, mode, depth + 1)
        return out

    def mutations(self, m: ModInfo) -> dict:
        """Module-level `NAME.append(x)` / `.add(x)` / `.extend(xs)` / `.update({...})` / `NAME[k] = x`."""
        cached = getattr(m, "_mutations", None)
        if cached is not None:
            return cached
        out: dict = {}
        stack = list(m.tree.body)
        while stack:
            st = stack.pop()
            if isinstance(st, (ast.If, ast.Try, ast.With, ast.For)):
                stack.extend(x for x in ast.iter_child_nodes(st) if isinstance(x, ast.stmt))
                for h in getattr(st, "handlers", ()):
                    stack.extend(h.body)
                continue
            if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and isinstance(st.value.func, ast.Attribute) \
                    and isinstance(st.value.func.value, ast.Name) and st.value.args and st.value.func.value.id in m.vars:
                nm, attr = st.value.func.value.id, st.value.func.attr
                if attr in ("append", "add"):
                    out.setdefault(nm, []).append((st.value.args[0], "one"))
                elif attr in ("extend", "update"):
                    out.setdefault(nm, []).append((st.value.args[0], "many"))
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in m.vars:
                        out.setdefault(t.value.id, []).append((st.value, "item"))
        m._mutations = out
        return out

    def subclasses(self, c: ClassInfo) -> list[ClassInfo]:
        if not hasattr(self, "_subs"):
            self._subs = {}
            for x in self.classes.values():
                for b in self.mro(x):
                    if b[0] == "type":
                        self._subs.setdefault(b[1].qual, []).append(x)
        return self._subs.get(c.qual, [])

    def all_defs(self) -> Iterator[FuncInfo]:
        yield from self.funcs.values()


@dataclass
class Ctx:
    mod: ModInfo
    func: FuncInfo | None
    cls: ClassInfo | None
    visiting: set = field(default_factory=set)


COPY_FUNCS = {"copy.copy", "copy.deepcopy", "copy", "deepcopy"}
# hops elements() / values_of() follow from a collection use back to its literal: `for fw in fws` -> a filter ->
# `plan["plugins"]` -> the helper's return -> another filter -> a copy -> the module constant takes about ten
COLLECTION_DEPTH = 16
# steps (elements() / values_of() calls) one call site may spend: chains through helpers with many returns branch,
# and the budget keeps that linear; the deepest chain in the tests and OSS validation takes a few hundred
COLLECTION_STEPS = 2000
BUILTINS = {"len", "str", "int", "float", "dict", "list", "set", "tuple", "print", "isinstance", "getattr", "setattr",
            "hasattr", "super", "open", "range", "enumerate", "zip", "map", "filter", "sorted", "min", "max", "sum",
            "any", "all", "bool", "type", "repr", "iter", "next", "round", "abs", "format", "id", "vars", "callable",
            "Exception", "ValueError", "KeyError", "TypeError", "RuntimeError", "NotImplementedError", "object",
            "property", "staticmethod", "classmethod", "bytes", "frozenset", "reversed", "divmod", "hash", "input"}

ENV_FUNCS = {"os.getenv", "os.environ.get", "os.environ.setdefault", "os.environ.pop", "decouple.config",
             "environ.Env", "os.environ.__getitem__"}


def module_of(path: str | None) -> str | None:
    if not path:
        return None
    cached = _MODULE_OF.get(path)
    if cached is not None or path in _MODULE_OF:
        return cached
    val = "/".join(path.split("/")[:-1]) or None
    _MODULE_OF[path] = val
    return val


_MODULE_OF: dict[str, str | None] = {}


class PythonPlugin(LanguagePlugin):
    name = "python"

    def __init__(self):
        self.program: PyProgram | None = None
        self.tests = None

    def detect(self, project: Project) -> bool:
        """A project marker at the root, or a .py file anywhere outside dependency / build / cache directories."""
        if any(project.exists(m) for m in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "manage.py", "Pipfile")):
            return True
        rules = path_rules(project, "python", base=DETECT_SKIP)
        for dp, dns, fns in os.walk(project.root):
            rd = rel_dir(project.root, dp)
            if any(fn.endswith(".py") and not rules.excluded(f"{rd}/{fn}" if rd else fn) for fn in fns):
                return True
            dns[:] = rules.prune(rd, dns, dot=True)
        return False

    def index(self, project: Project, builder: GraphBuilder, frameworks: list[FrameworkPlugin]) -> dict:
        t0 = time.time()
        prog = PyProgram(project)
        self.program = prog
        t_parse = time.perf_counter()
        st = prog.load(skip_migrations=not project.options.get("python_include_migrations"))
        parse_s = time.perf_counter() - t_parse
        t_resolve = time.perf_counter()
        self.file_report = prog.file_report
        from .tests import PyTests
        self.tests = PyTests(prog, builder)
        n_alias = self.tests.rootdir_aliases()
        for fw in frameworks:
            fw.register_hooks(prog)
        prog.clear_memo()
        b = builder
        for m in prog.modules.values():
            b.add_node("module", m.name, name=m.name, fqn=m.name, file=m.file, line=1, module=module_of(m.file), lang="python")
        for c in prog.classes.values():
            b.add_node("class", c.qual, name=c.name, fqn=c.qual, file=c.file, line=c.line,
                       end_line=getattr(c.node, "end_lineno", None), module=module_of(c.file), lang="python",
                       doc=ast.get_docstring(c.node))
            owner = c.outer.id if c.outer else c.module.id
            b.add_edge(owner, c.id, "CONTAINS", c.file, c.line, EXACT)
        for f in prog.funcs.values():
            b.add_node(f.kind, f.qual, name=f.name, fqn=f.qual, file=f.file, line=f.line,
                       end_line=getattr(f.node, "end_lineno", None), module=module_of(f.file), lang="python",
                       doc=ast.get_docstring(f.node),
                       attrs={"decorators": [ann_text(d) for d in f.decorators]} if f.decorators else None)
            b.add_edge(f.cls.id if f.cls else f.module.id, f.id, "CONTAINS", f.file, f.line, EXACT)
        # inheritance
        n_ext = 0
        for c in prog.classes.values():
            for bt in prog.bases(c):
                if bt[0] == "type":
                    b.add_edge(c.id, bt[1].id, "EXTENDS", c.file, c.line, EXACT)
                    n_ext += 1
                elif bt[0] == "ext":
                    b.nodes[c.id].attrs.setdefault("ext_bases", []).append(bt[1])
            # overrides: base method -> child override (dispatch)
            for name, f in c.methods.items():
                for bt in prog.mro(c):
                    if bt[0] == "type" and name in bt[1].methods and not name.startswith("__"):
                        b.add_edge(bt[1].methods[name].id, f.id, "OVERRIDDEN_BY", f.file, f.line, RESOLVED)
                        break
        # imports
        n_imp = 0
        for m in prog.modules.values():
            for st_ in m.import_nodes:
                if isinstance(st_, ast.Import):
                    for a in st_.names:
                        tm = prog.module(a.name)
                        if tm:
                            b.add_edge(m.id, tm.id, "IMPORTS", m.file, st_.lineno, EXACT); n_imp += 1
                elif isinstance(st_, ast.ImportFrom):
                    base = prog._abs_from(m, st_.module, st_.level)
                    tm = prog.module(base) if base else None
                    for a in st_.names:
                        sub = prog.module(f"{base}.{a.name}") if base else None
                        if sub:
                            b.add_edge(m.id, sub.id, "IMPORTS", m.file, st_.lineno, EXACT); n_imp += 1
                        elif tm:
                            b.add_edge(m.id, tm.id, "IMPORTS", m.file, st_.lineno, EXACT); n_imp += 1
        # calls + env reads
        conf_ct = {EXACT: 0, RESOLVED: 0, HEURISTIC: 0}
        n_env = 0
        from .refs import RefPass
        rp = RefPass(prog, b, Ctx)
        for f in list(prog.funcs.values()):
            ctx = Ctx(f.module, f, f.cls)
            # one walk per def: function references (refs.py) + its calls, in walk_body order
            calls: list = []
            body = {id(x) for x in f.node.body}
            rp.scan(f.id, [(c, f.node, id(c) in body) for c in ast.iter_child_nodes(f.node)], ctx, f.file, False, calls)
            dflt = _default_call_params(f.node)
            for sub in calls:
                da = {"default_arg": dflt[id(sub)]} if id(sub) in dflt else {}
                br = construction_branch(sub, f.node)
                for tgt, conf, via in prog.resolve_call(sub, ctx):
                    if isinstance(tgt, ClassInfo):
                        b.add_edge(f.id, tgt.id, "INSTANTIATES", f.file, sub.lineno, conf, **da, **br)
                        init = prog.find_method(tgt, "__init__")
                        if init:
                            b.add_edge(f.id, init.id, "CALLS", f.file, sub.lineno, conf, via="constructor", **da)
                    else:
                        b.add_edge(f.id, tgt.id, "CALLS", f.file, sub.lineno, conf, **({"via": via} if via else {}),
                                   **_recv_attr(prog, sub, tgt), **da)
                    conf_ct[conf] += 1
            n_env += self.env_reads(prog, b, f.id, f.node, ctx)
        for m in prog.modules.values():
            n_env += self.env_reads(prog, b, m.id, m.tree, Ctx(m, None, None), top_only=True)
        # stored attributes -> field:<Class>.<attr> nodes with READS_PROP / WRITES_PROP (fields.py, #88)
        from .fields import index as fields_index
        fld_st = fields_index(prog, b, Ctx, walk_body)
        refs = self.references_and_entries(prog, b, conf_ct, rp)
        from .values import Values
        val_st = Values(prog, b).run()
        # programs started in a subprocess (`python -m pkg.cli`, console scripts) -> their entry points (subproc.py)
        from .subproc import Subprocesses
        sub_st = Subprocesses(prog, b, Ctx, FuncInfo, ClassInfo, dotted, walk_body, rp,
                              root=project.root).link()
        if sub_st:
            refs["subprocess"] = sub_st
        # python-socketio / Flask-SocketIO events -> endpoint:socketio:<namespace>#<event> (protocol model, #31)
        from .socketio import index as socketio_index
        sio_st = socketio_index(prog, b, walk_body)
        if sio_st:
            refs["socketio"] = sio_st
        # settings dicts / URLs -> external-system facts (cg_code_graph/external.py, #40)
        from .external import index as ext_index
        if (n_ext := ext_index(prog, b, walk_body)):
            refs["external_settings"] = n_ext
        from .http_client import index as http_client_index
        if (n_http := http_client_index(prog, b, project.root)):
            refs["http_clients"] = n_http
        # LLM tools, MCP servers / clients, agents -> endpoint:llm_tool / mcp_* (protocol model, #66)
        from .aitools import index as ai_index
        ai_st = ai_index(prog, b, walk_body, Ctx)
        if ai_st:
            refs["ai_tools"] = ai_st
        from .inference import index as inf_index
        inf_st = inf_index(prog, b)
        if inf_st:
            refs["inference"] = inf_st
        # pytest / unittest: test code marked attrs.test, test cases, fixtures, HTTP test requests (tests.py)
        with gc_paused():
            tests_st = self.tests.index()
        if tests_st and n_alias:
            tests_st["rootdir_import_names"] = n_alias
        st.update({"classes": len(prog.classes), "functions": sum(1 for f in prog.funcs.values() if f.kind == "function"),
                   "methods": sum(1 for f in prog.funcs.values() if f.kind == "method"), "imports": n_imp,
                   "extends": n_ext, "calls": conf_ct, "env_reads": n_env, **refs, "values": val_st,
                   **fld_st,
                   **({"tests": tests_st} if tests_st else {}),
                   "parse_error_files": [e["file"] for e in prog.parse_errors[:20]],
                   "roots_mode": prog.root_plan.mode, "source_roots": prog.roots_report,
                   **({"roots_warnings": prog.root_plan.warnings} if prog.root_plan.warnings else {}),
                   **({"roots_ambiguous": {"count": len(prog.root_plan.ambiguous), "samples": prog.root_plan.ambiguous[:5]}}
                      if prog.root_plan.ambiguous else {}),
                   **({"module_name_collisions": {"count": prog.root_plan.n_collisions,
                                                  "path_named": prog.root_plan.n_requalified,
                                                  "samples": prog.root_plan.collisions[:5]}}
                      if prog.root_plan.n_collisions else {}),
                   # #78: inference cut short (attribute type cycles, per-expression work budget) -> those types unknown
                   **({"inference_limits": dict(prog.infer_stats)} if any(prog.infer_stats.values()) else {}),
                   "seconds": round(time.time() - t0, 2),
                   "timings": {"parse_extract": round(parse_s, 4),
                               "resolve": round(time.perf_counter() - t_resolve, 4)}})
        return st

    def link_test_requests(self, b, st: dict) -> None:
        """The HTTP requests of test code, matched to the routes the framework plugins added (runs after them)."""
        tests = getattr(self, "tests", None)
        if tests is not None and tests.pending:
            http = tests.match_http()
            if http:
                st.setdefault("tests", {})["http"] = http

    def after_frameworks(self, b, st: dict) -> None:
        """A function a framework plugin wired up (Django route -> view, signal -> receiver, task) keeps that precise
        edge; the module-level reference to it (`path("x/", views.x)`, `@router.get(...)`) is the same registration
        seen syntactically and is dropped."""
        code = {"function", "method", "module", "class", "script", "field", "test"}
        wired = set()
        for e in b.edges.values():
            if e.kind in ("CONTAINS", "REFERENCES_FN") or e.kind.startswith("TEST_"):
                continue
            n = b.nodes.get(e.src)
            if n is not None and n.lang == "python" and n.kind not in code:
                wired.add(e.dst)
        drop = [k for k, e in b.edges.items() if e.kind == "REFERENCES_FN" and e.src.startswith("module:") and e.dst in wired]
        # a resolved route decorator (`Scaffold.route` / `.get` / `.post`) references every view it ever received;
        # walking that from one registration call fans out to every other view (#221). ROUTES_TO already wires them.
        from ...blindspots import ROUTE_DECOS
        # route decorators and the other Scaffold callback registrations (`before_app_request`, …)
        reg_decos = ROUTE_DECOS | {
            "before_request", "after_request", "teardown_request", "teardown_appcontext",
            "before_app_request", "after_app_request", "teardown_app_request",
            "context_processor", "url_defaults", "url_value_preprocessor", "errorhandler",
            "endpoint", "template_filter", "app_template_filter",
        }
        drop += [k for k, e in b.edges.items()
                 if e.kind == "REFERENCES_FN" and (e.attrs or {}).get("how") == "decorator"
                 and (n := b.nodes.get(e.src)) is not None and n.kind in ("function", "method") and n.name in reg_decos]
        for k in drop:
            del b.edges[k]
        if drop:
            st["references_superseded"] = len(drop)

    @staticmethod
    def _call_edges(prog: PyProgram, b, src: str, file: str, stmts, ctx: Ctx, conf_ct: dict) -> None:
        """CALLS / INSTANTIATES from `src` for the calls in module-level statements (a script body)."""
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            for sub in ast.walk(st):
                if not isinstance(sub, ast.Call):
                    continue
                br = construction_branch(sub, st)
                for tgt, conf, via in prog.resolve_call(sub, ctx):
                    if isinstance(tgt, ClassInfo):
                        b.add_edge(src, tgt.id, "INSTANTIATES", file, sub.lineno, conf, **br)
                        init = prog.find_method(tgt, "__init__")
                        if init:
                            b.add_edge(src, init.id, "CALLS", file, sub.lineno, conf, via="constructor")
                    else:
                        b.add_edge(src, tgt.id, "CALLS", file, sub.lineno, conf, **({"via": via} if via else {}),
                                   **_recv_attr(prog, sub, tgt))
                    conf_ct[conf] += 1

    def references_and_entries(self, prog: PyProgram, b, conf_ct: dict, rp) -> dict:
        """Function references (REFERENCES_FN), decorator calls, `__main__` blocks / `__main__.py` / packaging entry
        points as `script` entry nodes, framework registrations (MCP tools, click / typer commands). See refs.py."""
        from .refs import is_main_guard, packaging_entry_points
        for m in prog.modules.values():
            mctx = Ctx(m, None, None)
            body = list(m.tree.body)
            if m.name == "__main__" or m.name.endswith(".__main__"):
                pkg = m.name.rpartition(".")[0]
                label = f"python -m {pkg}" if pkg else f"python {m.file}"
                sid = b.add_node("script", m.name, name=label, fqn=label,
                                 file=m.file, line=1, module=module_of(m.file), lang="python", entry_kind="main",
                                 attrs={"via": "__main__.py", "module": m.name})
                b.add_edge(m.id, sid, "CONTAINS", m.file, 1, EXACT)
                self._call_edges(prog, b, sid, m.file, body, mctx, conf_ct)
                rp.scan(sid, [(st, m.tree) for st in body], mctx, m.file, True)
                rp.object_calls(sid, body, mctx, m.file)
                rp.stats["main_blocks"] += 1
                continue
            mains = [st for st in body if isinstance(st, ast.If) and is_main_guard(st.test)]
            rest = [st for st in body if not any(st is x for x in mains)] + [x for st in mains for x in st.orelse]
            rp.scan(m.id, [(st, m.tree) for st in rest], mctx, m.file, True)
            for st in mains:
                name = f"python -m {m.name}" if "." in m.name else f"python {m.file}"
                sid = b.add_node("script", m.name, name=name, fqn=name, file=m.file, line=st.lineno,
                                 module=module_of(m.file), lang="python", entry_kind="main",
                                 attrs={"via": "__main__ block", "module": m.name})
                b.add_edge(m.id, sid, "CONTAINS", m.file, st.lineno, EXACT)
                self._call_edges(prog, b, sid, m.file, st.body, mctx, conf_ct)
                rp.scan(sid, [(x, st) for x in st.body], mctx, m.file, True)
                rp.object_calls(sid, st.body, mctx, m.file)
                rp.stats["main_blocks"] += 1
        # packaging entry points (console / GUI scripts, plugin groups), resolved through the source roots
        plan = prog.root_plan
        try:
            projects = [""] + plan._nested_projects()
        except Exception:  # noqa: BLE001
            projects = [""]
        for ep in packaging_entry_points(prog.root, projects):
            self._entry_point(prog, b, rp, ep)
        rp.finish()
        st = rp.stats
        out = {"references": st["references"], "decorator_calls": st["decorator_calls"],
               "script_entries": {"main_blocks": st["main_blocks"], "packaging": st["entry_points"]}}
        if st["registrations"]:
            out["registrations"] = st["registrations"]
        if st["entry_points_unresolved"]:
            out["entry_points_unresolved"] = {"count": len(st["entry_points_unresolved"]),
                                              "samples": st["entry_points_unresolved"][:5]}
        return out

    @staticmethod
    def _entry_point(prog: PyProgram, b, rp, ep: dict) -> None:
        from .refs import SCRIPT_GROUPS
        group, name = ep["group"], ep["name"]
        target = ep["target"].split("[", 1)[0].strip()
        modname, _, attr = target.partition(":")
        m = prog.module(modname.strip())
        if m is None:
            rp.stats["entry_points_unresolved"].append(f"{ep['declared_in']}: {name} = {ep['target']}")
            return
        obj = ("mod", m)
        for i, part in enumerate(p for p in attr.strip().split(".") if p):
            obj = prog.lookup(m.name, part) if i == 0 else prog.member(obj, part)
            if obj is None:
                break
        if obj is None:
            rp.stats["entry_points_unresolved"].append(f"{ep['declared_in']}: {name} = {ep['target']}")
            return
        key = f"{group}:{name}"
        if f"script:{key}" in b.nodes and ep["project"]:
            key = f"{group}:{ep['project']}/{name}"
        is_script = group in SCRIPT_GROUPS
        label = f"{SCRIPT_GROUPS[group]} {name}" if is_script else f"{group} entry point {name}"
        sid = b.add_node("script", key, name=label, fqn=label, file=ep["file"], line=ep["line"], module=module_of(ep["file"]),
                         lang="python", entry_kind="main" if is_script else "public_api",
                         attrs={"via": "packaging entry point", "group": group, "script": name, "target": ep["target"],
                                "declared_in": ep["declared_in"]})
        rp.stats["entry_points"] += 1
        f, ln = ep["file"], ep["line"]
        if obj[0] in ("func", "bound"):
            b.add_edge(sid, obj[1].id, "CALLS", f, ln, EXACT, via="entry_point")
            n = b.nodes.get(obj[1].id)
            if n is not None:
                if n.attrs is None:
                    n.attrs = {}
                n.attrs.setdefault("scripts", [])
                if name not in n.attrs["scripts"]:
                    n.attrs["scripts"].append(name)
        elif obj[0] == "type":
            c = obj[1]
            b.add_edge(sid, c.id, "INSTANTIATES", f, ln, EXACT)
            init = prog.find_method(c, "__init__")
            if init:
                b.add_edge(sid, init.id, "CALLS", f, ln, EXACT, via="entry_point")
            for mn, mf in sorted(c.methods.items()):
                if not mn.startswith("_"):
                    rp.ref(sid, mf, "entry point", f, ln)
        elif obj[0] == "mod":
            for fn_name, fn in sorted(obj[1].funcs.items()):
                if not fn_name.startswith("_"):
                    rp.ref(sid, fn, "entry point", f, ln)
        elif obj[0] == "var":
            for fn in rp.var_regs.get((obj[1].name, obj[2]), []):
                rp.ref(sid, fn, "entry point", f, ln, via="registered command")
            b.nodes[sid].attrs["target_kind"] = "object"

    @staticmethod
    def env_key(prog: PyProgram, call: ast.Call, ctx: Ctx) -> tuple[str, str] | None:
        """(key, via) when `call` reads an environment variable."""
        fn = call.func
        d = dotted(fn)
        if not call.args:
            return None
        key = const_str(call.args[0])
        if key is None:
            return None
        if isinstance(fn, ast.Attribute):
            base = prog.infer(fn.value, ctx)
            bname = base[1] if base and base[0] in ("ext", "einst") else None
            if bname in ("os.environ",) and fn.attr in ("get", "setdefault", "pop"):
                return key, f"os.environ.{fn.attr}"
            if bname in ("environ.Env",) and base[0] == "einst":
                return key, f"env.{fn.attr}"
            if base and base[0] == "einst" and bname and bname.endswith("environ.Env"):
                return key, f"env.{fn.attr}"
            if d and d.endswith("environ.get") and d.split(".")[0] == "os":
                return key, "os.environ.get"
        t = prog.infer(fn, ctx)
        if t and t[0] == "ext":
            if t[1] in ("os.getenv", "os.environ.get", "decouple.config", "os.environ.setdefault"):
                return key, t[1]
        if t and t[0] == "einst" and t[1].endswith("environ.Env"):
            return key, "env()"
        return None

    def env_reads(self, prog, b, src, node, ctx, top_only=False) -> int:
        n = 0
        it = node.body if top_only else None
        nodes = []
        if top_only:
            for st in it:
                if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                nodes.extend(ast.walk(st))
        else:
            nodes = walk_body(node)
        for sub in nodes:
            if isinstance(sub, ast.Call):
                r = self.env_key(prog, sub, ctx)
                if r:
                    b.add_edge(src, b.add_node("env", r[0], lang="env"), "READS_ENV", ctx.mod.file, sub.lineno, EXACT, via=r[1])
                    n += 1
            elif isinstance(sub, ast.Subscript) and isinstance(sub.ctx, ast.Load):
                k = const_str(sub.slice)
                if k:
                    t = prog.infer(sub.value, ctx)
                    if t and t[0] == "ext" and t[1] == "os.environ":
                        b.add_edge(src, b.add_node("env", k, lang="env"), "READS_ENV", ctx.mod.file, sub.lineno, EXACT, via="os.environ[]")
                        n += 1
        return n
