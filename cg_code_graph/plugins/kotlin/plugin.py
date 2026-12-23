"""Kotlin language plugin (Android, Kotlin Multiplatform, Ktor, Spring).

Heuristic mode: a tree-sitter-kotlin syntax layer. Declarations (packages, classes, interfaces, objects, companion
objects, anonymous `object : X { }` as `Class.1` / `Class.method.1`, top-level / extension functions, methods) become nodes; calls are resolved by name: the enclosing class and
its supertypes, then a parameter / property type (`api.order()` with `api: OrdersApi`), imports, the same package, and
finally the name alone (one method: `binding: name`; two to five: a `candidate` edge to each). Every resolved reference is labelled `heuristic`, as for Rust and C / C++ without
their indexers. Exact mode (exact.py): a scip-java index of the Gradle / Maven build (`--scip`,
CG_KOTLIN_SCIP_FILE, or an opted-in scip-java run with CG_KOTLIN_SCIP=1) replaces the call edges with
compiler-resolved ones; without a JDK / scip-java the heuristic layer stays, and coverage says why.

Framework facts read from the same syntax tree:
  HTTP clients    Retrofit interfaces (@GET("users/{id}") ...; base URL from Retrofit.Builder().baseUrl("...")),
                  per-interface / BuildConfig base URLs, Ktor client (client.get("..."), client.get { url("...") },
                  client.request { method = HttpMethod.Post }), OkHttp Request.Builder().url("...") -> http:<METHOD> <path>
  servers         Ktor routing { route("/a") { get("/{id}") { } } } and type-safe resources get<Res> { } with
                  authenticate("x") { } as a guard; SecurityFilterChain requestMatchers(...).hasRole(...) as guards;
                  Spring @RestController / @RequestMapping / @GetMapping ... with @PreAuthorize / @Secured /
                  @RolesAllowed -> route:<METHOD> <uri>; @Scheduled (scheduled) and @KafkaListener / @RabbitListener /
                  @JmsListener / @EventListener (listener) entry points
  Android         AndroidManifest.xml activities (ui_page), services / receivers / providers (listener) and deep links
                  (<data scheme/host/path>) as pages; Worker / CoroutineWorker / JobService subclasses (queue_job);
                  Jetpack Compose Navigation composable("orders/{id}") / composable<OrderRoute>(...) { } / Navigation 3
                  entry<Key> { } as pages and
                  navController.navigate(...) as NAVIGATES_TO
  Multiplatform   KMP source sets (androidMain, iosMain, jvmMain, jsMain ...) as platform conditions (#7 tags), and
                  `expect` declarations -> their `actual` implementations (IMPLEMENTED_BY)
  tables          Spring Data repositories (JpaRepository<Entity, ID> ...) and Exposed table objects -> READS_TABLE /
                  WRITES_TABLE
Test code (src/test, src/androidTest, *Test source sets, *Test.kt) carries attrs.test; @Test / @ParameterizedTest /
@RepeatedTest / @TestFactory functions are `test` entries with attrs.framework (junit5, junit4, kotlin-test, testng, kotest)
from the file's imports; they count as test cases in `cg tests`.
"""
from __future__ import annotations

import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ...core.syntax_errors import merge, tree_spans
from .reparse import reparse_members
from ...core.fsutil import keep_file
from ...core.model import EXACT, HEURISTIC, RESOLVED
from ...core.paths import rules as path_rules
from ...core.plugin import GraphBuilder, LanguagePlugin, Project
from ...core.jobs import map_ordered
from ..native.ts import TreeSitterMissing

EXTS = (".kt", ".kts")
# an unknown receiver whose method name is declared on more classes than this gets no candidate edges (#83 item 6)
MAX_CANDIDATES = 5
VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}
KTOR_WS = {"webSocket", "webSocketRaw"}                       # Ktor server `webSocket("/chat") { }` -> route:WS (#32)
KTOR_WS_CLIENT = {"webSocket", "ws", "wss", "webSocketSession", "webSocketRaw", "wsRaw", "wssRaw"}
RETROFIT = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
# Exposed tables (`object Users : IntIdTable("users")`): calls on them read / write the table.
# Spring Data repositories and filter chains live in plugins/jvm/spring.py, shared with Java.
EXPOSED_TABLES = r"(?:Table|IdTable|IntIdTable|LongIdTable|UUIDTable|UIntIdTable|ULongIdTable|CompositeIdTable)"
DATA_WRITE = re.compile(r"^(save|delete|remove|insert|update|upsert|batchInsert|batchUpsert|replace|persist|merge|"
                        r"flush|truncate)")
DATA_READ = re.compile(r"^(find|get|read|query|search|stream|count|exists|select|selectAll|all|slice|fetch|load)")
WORKER_BASES = {"Worker", "CoroutineWorker", "ListenableWorker", "RxWorker", "JobService", "JobIntentService"}
LIFECYCLE = re.compile(r"^(on[A-Z]\w*|doWork|startWork|createWork|query|insert|update|delete|getType)$")
TEST_ANNOTATIONS = {"Test", "ParameterizedTest", "RepeatedTest", "TestFactory", "TestTemplate"}
TEST_FRAMEWORKS = (("org.junit.jupiter.", "junit5"), ("org.junit.", "junit4"), ("kotlin.test.", "kotlin-test"),
                   ("org.testng.", "testng"), ("io.kotest.", "kotest"))
TEST_PATH = re.compile(r"(^|/)(src/(test|androidTest|testDebug|testRelease|\w+Test)/|tests?/)|(Test|Tests|Spec)\.kt$")
# `iosMain`, and the test sets built for one platform (`iosTest`, `androidUnitTest`, `androidInstrumentedTest`, #86)
SOURCE_SET = re.compile(r"(?:^|/)src/((\w+?)(?:Main|Test|UnitTest|InstrumentedTest))/")
SET_PLATFORM = {"android": "android", "androidHost": "android", "androidDevice": "android", "ios": "ios",
                "iosArm64": "ios", "iosX64": "ios", "iosSimulatorArm64": "ios",
                "apple": "ios", "macos": "macos", "macosArm64": "macos", "macosX64": "macos", "js": "web",
                "wasmJs": "web", "wasm": "web", "linux": "linux", "linuxX64": "linux", "mingw": "windows",
                "mingwX64": "windows", "jvm": "jvm"}
TEMPLATE = re.compile(r"\$\{([^{}]*)\}|\$([A-Za-z_]\w*)")
# Ktor path parameters `{id}` / `{id:regex}` normalized to `{id}` for route keys
_KTOR_PARAM_RE = re.compile(r"\{(\w+)(?::[^{}]*)?\}")


def parser():
    try:
        from tree_sitter import Language, Parser
        import tree_sitter_kotlin as m
    except ImportError as e:  # pragma: no cover - depends on the environment
        raise TreeSitterMissing(f"tree-sitter grammar for kotlin not installed ({e}); "
                                f"pip install tree-sitter tree-sitter-kotlin") from e
    return Parser(Language(m.language()))


_KT_TLS = threading.local()


def _thread_parser():
    p = getattr(_KT_TLS, "parser", None)
    if p is None:
        _KT_TLS.parser = p = parser()
    return p


def _parse_kotlin_file(payload: tuple) -> dict:
    """Read, rewrite and parse one Kotlin file. Thread-safe: each thread owns a parser."""
    root, rel = payload
    try:
        src = (Path(root) / rel).read_bytes()
    except OSError:
        return {"rel": rel, "kind": "failed"}
    p = _thread_parser()
    psrc, n_susp = _suspend_lambdas(src)
    psrc, n_route = _route_calls(psrc)
    psrc, n_kw = _keyword_calls(psrc)
    tree = p.parse(psrc)
    dropped: list = []
    reparsed = False
    if tree.root_node.has_error:
        nt, dropped, _ = reparse_members(p, psrc, tree)
        if nt is not None:
            tree = nt
            reparsed = True
    kf = KFile(rel, src, tree)
    err = None
    if tree.root_node.has_error or dropped:
        err = merge(tree_spans(tree.root_node) + [list(x) for x in dropped])
    return {"rel": rel, "kind": "ok", "src": src, "kf": kf, "n_susp": n_susp, "n_route": n_route,
            "n_kw": n_kw, "reparsed": reparsed, "dropped": len(dropped), "err": err}


def source_files(root: Path, project=None) -> list[str]:
    rules = path_rules(project, "kotlin")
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


def template(raw: str) -> str:
    """Kotlin string literal source -> URL template: "orders/$id" -> orders/{id}, "${base}/x" -> {base}/x."""
    s = raw
    if s.startswith('"""'):
        s = s[3:-3]
    elif s.startswith('"'):
        s = s[1:-1]

    def rep(m):
        expr = (m.group(1) or m.group(2) or "").strip()
        name = re.sub(r"[^\w.]", "", expr).split(".")[-1] or "?"
        return "{" + name + "}"
    return TEMPLATE.sub(rep, s)


def split_url(t: str) -> tuple[str | None, str]:
    """(origin, path) of a URL template; origin = scheme://host or a leading {placeholder}; query dropped."""
    t = t.split("?")[0].split("#")[0]
    m = re.match(r"^([a-zA-Z][\w+.-]*://[^/]*)(.*)$", t)
    origin = None
    if m:
        origin, t = m.group(1), m.group(2)
    else:
        m = re.match(r"^(\{[^{}/]*\})(/.*|)$", t)
        if m and not t.startswith("{/"):
            origin, t = m.group(1), m.group(2)
    if not t.startswith("/"):
        t = "/" + t
    return origin, t


def join_path(base: str, p: str) -> str:
    if not p:
        return base or "/"
    if p.startswith("/") and base:
        return base.rstrip("/") + p
    return (base.rstrip("/") + "/" + p) if base else ("/" + p.lstrip("/"))


@dataclass
class Decl:
    id: str
    kind: str
    name: str
    fqn: str
    file: str
    line: int
    end: int
    cls: str | None = None             # enclosing class fqn
    supers: list = field(default_factory=list)
    annotations: list = field(default_factory=list)   # (name, first string arg or None, raw text)
    modifiers: set = field(default_factory=set)
    receiver: str | None = None
    types: dict = field(default_factory=dict)          # param / property name -> type name
    test: bool = False
    name_line: int | None = None                        # line of the name identifier (SCIP definitions sit there)
    slots: list = field(default_factory=list)           # value parameters (name, function-type arity or None)


def _module_root(rel: str) -> str:
    """The Gradle module directory of a source file: the path before its `src/` directory."""
    i = rel.find("/src/")
    return "" if rel.startswith("src/") or i < 0 else rel[:i]



# tree-sitter-kotlin 1.1.0 cannot parse a suspend lambda used as an expression (`val b = suspend { 1 }`,
# `X to suspend { ... }`): the error swallows the declarations around it (#81). `suspend` becomes seven spaces in
# front of the `{`, the same length, so byte offsets and the names read from the original source stay as written.
_SUSPEND_LAMBDA = re.compile(rb"(=|\(|,|\[|\bto|\breturn|->|&&|\|\||\?:)(\s*)suspend(\s*\{)")


# A suspend lambda that starts a statement (`suspend { ... }.runCatchingUpdatingState(state)`) errors the same way;
# blanked, the lambda would become the trailing lambda of the previous line's call, so `suspend` becomes `;` and six
# spaces (#104). Not after a line that continues into it (an operator, `=`, `(`, `,`, `.`).
_SUSPEND_STMT = re.compile(rb"(?m)^([ \t]*)suspend([ \t]*\{)")
_CONTINUES = (b"=", b"(", b",", b"[", b".", b"->", b"&&", b"||", b"?:", b"+", b"-", b"*", b"/", b"to", b"return")


def _suspend_lambdas(src: bytes) -> tuple[bytes, int]:
    if b"suspend" not in src:
        return src, 0
    out, n = _SUSPEND_LAMBDA.subn(lambda m: m.group(1) + m.group(2) + b" " * 7 + m.group(3), src)

    def stmt(m):
        nonlocal n
        before = out[:m.start()].rstrip()
        prev = before[before.rfind(b"\n") + 1:].split(b"//")[0].rstrip()
        if prev.endswith(_CONTINUES):
            return m.group(0)
        n += 1
        return m.group(1) + b";" + b" " * 6 + m.group(2)
    if b"suspend" in out:
        out = _SUSPEND_STMT.sub(stmt, out)
    return out, n


# A statement line starting with `get` / `set` right after a `val` / `var` (Ktor routing: `val x = ...` then
# `get("/path") { }`) parses as that property's accessor and the error swallows the whole function (#104). A getter
# or setter takes `()` / `(value)`, never a string, a lambda or type arguments, so for `get("...")`, `get { }` and
# `get<T>` the whitespace character in front of `get` / `set` becomes `;`. That ends the declaration and keeps every
# byte offset.
_ROUTE_ACCESSOR = re.compile(rb"([ \t]*)[ \t]((?:get|set)\s*(?:\(\s*(?:\"|\"\"\")|\{|<))")
# `var x by remember { mutableStateOf(..) }`, `by rememberSaveable { .. }`, `by mutableStateOf(..)`,
# `by vm.state.collectAsState()` / `collectAsStateWithLifecycle()`, `by produceState(..)`, `by derivedStateOf { }`
LOCAL_STATE = re.compile(r"\b(var|val)\s+(\w+)(?:\s*:\s*[^=\n]+?)?\s+by\s+(?:remember(?:Saveable)?\b[^\n{]*\{\s*"
                         r"(mutable\w*StateOf|derivedStateOf|mutableStateListOf|mutableStateMapOf)"
                         r"|(mutable\w*StateOf|derivedStateOf)\s*[({]|[\w.]*?\b(collectAs\w*State\w*)\s*\("
                         r"|(produceState|observeAsState|subscribeAsState)\b|[\w.]*?\.(observeAsState|subscribeAsState)\s*\()")
_DECL_LINE = re.compile(rb"^\s*(?:(?:private|internal|public|protected|const|lateinit|override|open)\s+)*(?:val|var)\s")


def _route_calls(src: bytes) -> tuple[bytes, int]:
    if b"get" not in src and b"set" not in src:
        return src, 0
    lines = src.split(b"\n")
    n, prev = 0, b""
    for i, ln in enumerate(lines):
        m = _ROUTE_ACCESSOR.match(ln)
        # only after a complete declaration line: `val h = X().apply {` + `set("k", v)` is a call inside the lambda
        if m and _DECL_LINE.match(prev) and not prev.rstrip().endswith((b"{", b"(", b"[", b",", b"=", b"->", b".")):
            lines[i] = m.group(1) + b";" + ln[m.end(1) + 1:]
            n += 1
        t = ln.strip()
        if t and not t.startswith((b"//", b"/*", b"*", b"@")):
            prev = ln
    return (b"\n".join(lines), n) if n else (src, 0)


# `dynamic` is the Kotlin/JS type keyword in the grammar, so a call or declaration named `dynamic` (`fun
# Route.dynamic()`, `dynamic()` in a Ktor module) is a parse error. Its last letter is upper-cased in the parsed copy
# only; names come from the original bytes (#104).
_DYNAMIC_CALL = re.compile(rb"(?<![\w$])(dynami)c(?=\s*\()")


def _keyword_calls(src: bytes) -> tuple[bytes, int]:
    if b"dynamic" not in src:
        return src, 0
    return _DYNAMIC_CALL.subn(rb"\1C", src)


def _route_type(text: str) -> str | None:
    """Destination class a typed navigation names: `VaultRoute`, `route = SetupUnlockRoute.AsRoot`,
    `VaultItemListingRoute.Folder(id)`, `com.x.FooRoute` -> `VaultRoute`, `SetupUnlockRoute.AsRoot`,
    `VaultItemListingRoute.Folder`, `FooRoute` (package segments and generic arguments dropped)."""
    m = re.match(r"\s*(?:route\s*=\s*)?([A-Za-z_][\w.]*)", text or "")
    if not m:
        return None
    segs = m.group(1).split(".")
    i = next((k for k, x in enumerate(segs) if x[:1].isupper()), None)
    if i is None:
        return None
    out = []
    for x in segs[i:]:
        if not x[:1].isupper():
            break                                   # `Screen.Home.route`: a property of the destination
        out.append(x)
    return ".".join(out)


class KFile:
    def __init__(self, rel: str, src: bytes, tree):
        self.rel, self.src, self.tree = rel, src, tree
        self.package = ""
        self.imports: dict[str, str] = {}     # short name -> fqn
        self.star: list[str] = []
        self.test = bool(TEST_PATH.search(rel))
        m = SOURCE_SET.search(rel)
        self.source_set = m.group(2) if m else None
        self.source_set_dir = m.group(1) if m else None


# mutating calls on a stored MutableList / MutableSet / MutableMap / StateFlow field: `items.add(x)` writes `items`
KOTLIN_MUTATING = frozenset({
    "add", "addAll", "remove", "removeAll", "removeAt", "removeIf", "removeFirst", "removeLast", "retainAll", "clear",
    "put", "putAll", "set", "getOrPut", "compute", "computeIfAbsent", "merge", "sort", "sortBy", "sortWith",
    "sortByDescending", "shuffle", "reverse", "fill", "update"})


class KotlinPlugin(LanguagePlugin):
    name = "kotlin"

    def detect(self, project: Project) -> bool:
        self._files = source_files(project.root, project)
        return any(f.endswith(".kt") for f in self._files)

    def t(self, n) -> str:
        return self.cur.src[n.start_byte:n.end_byte].decode("utf-8", "replace")

    # ------------------------------------------------------------------ index
    def index(self, project: Project, builder: GraphBuilder, frameworks) -> dict:
        t0 = time.time()
        p = parser()
        self.b = builder
        self.project = project
        files = getattr(self, "_files", None)
        if files is None:
            files = source_files(project.root, project)
        self.decls: dict[str, Decl] = {}
        self.rets: dict[str, str] = {}       # function / method id -> declared (or constructed) result type text (#109)
        self._ksrc: dict[str, bytes] = {}
        self.test_fw: dict[str, str | None] = {}
        self._fd = None
        self.by_name: dict[str, list[Decl]] = defaultdict(list)
        self.classes: dict[str, Decl] = {}
        self._anon_n: dict[str, int] = defaultdict(int)
        self.class_short: dict[str, list[Decl]] = defaultdict(list)
        self.members: dict[str, dict[str, list[Decl]]] = defaultdict(lambda: defaultdict(list))
        self.calls: list[tuple] = []
        self.unresolved_calls: list[tuple] = []          # (owner_id, name, receiver, line, file obj, decl)
        self.call_branch: dict = defaultdict(list)  # (owner, line, name) -> branches in source order (#88, #235)
        self.call_default: dict = {}          # (owner_id, line, name) -> parameter whose default holds the call (#212)
        self.call_args: dict = {}             # (owner_id, line, name) -> (positional count, named labels, trailing lambda)
        self.fn_params: dict = {}             # function id -> [(name, has default, function type)]
        # properties with a custom accessor, `by lazy` or a delegate are nodes (#89); kept out of by_name / members so
        # a call `x()` never binds to one
        self.props: dict[str, dict] = {}                                   # decl id -> {"property", "accessors"}
        self.props_by_name: dict[str, list[Decl]] = defaultdict(list)
        self.prop_members: dict[str, dict[str, list[Decl]]] = defaultdict(lambda: defaultdict(list))
        self.prop_at: dict[tuple, Decl] = {}                               # (file, start byte) -> decl
        # interface / abstract `val` with no accessor: a node only when an override has one (#105)
        self.abstract_props: dict[str, dict[str, tuple]] = defaultdict(dict)
        self.locals: dict[tuple, list] = {}                                # (file, enclosing id) -> local functions
        self.stored_names: set[str] = set()                                # plain stored properties / ctor vals
        # stored properties of a class / enum are `field:<Type>.<name>` nodes with READS_PROP / WRITES_PROP (#88)
        self.fields: dict[str, dict[str, str]] = defaultdict(dict)        # class fqn -> name -> field id
        self.field_names: set[str] = set()
        self.local_state: dict[str, dict[str, str]] = defaultdict(dict)   # function id -> local state name -> field id
        self.copies: list[tuple] = []         # (owner, receiver (type, text), [(arg name, line)], kf, decl): `x.copy(a = 1)`
        self.frefs: list[tuple] = []          # (owner_id, name, receiver (type, text) | None, line, file, decl, write)
        self.reads: list[tuple] = []          # (owner_id, name, receiver node, line, file obj, decl, read | write)
        self.fnrefs: list[tuple] = []         # callable references recv::fn / ::fn / Type::fn (REFERENCES_FN)
        self.http: list[dict] = []
        self.navs: list[tuple] = []
        self.base_urls: set[str] = set()
        self.api_base: dict[str, set] = defaultdict(set)    # Retrofit interface short name -> base URLs it is built with
        self.build_config = self._build_config(project.root, files)
        self.st = defaultdict(int)
        from ..jvm import spring as spring_mod
        spring_mod.prepare(self, project.root)
        self.values: dict[str, dict[str, str]] = defaultdict(dict)   # owner fqn / pkg:<package> -> name -> id
        self.value_fq: dict[str, str] = {}                           # fqn -> id (imports name them)
        self.const_str: dict[str, tuple] = {}     # constant id -> (string literal source, KFile, owner Decl) (#67)
        kfiles, failed = [], []
        errs: dict[str, list] = {}
        t_parse = time.perf_counter()
        root_s = str(project.root)
        for rec in map_ordered(_parse_kotlin_file, [(root_s, rel) for rel in files], processes=False):
            rel = rec["rel"]
            if rec["kind"] != "ok":
                failed.append(rel)
                continue
            if rec["n_susp"]:
                self.st["suspend_lambdas_rewritten"] += rec["n_susp"]
                self.st["files_with_suspend_lambdas"] += 1
            if rec["n_route"]:
                self.st["accessor_like_calls_rewritten"] += rec["n_route"]
            if rec["n_kw"]:
                self.st["keyword_named_calls_rewritten"] += rec["n_kw"]
            if rec["reparsed"]:
                self.st["files_reparsed_by_member"] += 1
                self.st["members_dropped_by_reparse"] += rec["dropped"]
            kf = rec["kf"]
            self._ksrc[rel] = rec["src"]            # names and text from the original bytes; offsets are unchanged
            if rec["err"] is not None:
                self.st["files_with_syntax_errors"] += 1
                errs[rel] = rec["err"]
            kfiles.append(kf)
        parse_s = time.perf_counter() - t_parse
        self._kf_by_rel = {kf.rel: kf for kf in kfiles}
        for kf in kfiles:            # pass 1: declarations
            self.cur = kf
            self._header(kf)
            if kf.test:
                self.test_fw[kf.rel] = self._test_framework(kf)
            self._decls(kf.tree.root_node, kf, None, None)
        self._data_models(kfiles)
        self.nav_wrappers = self._nav_wrappers(kfiles)
        for kf in kfiles:            # pass 2: references and framework facts
            self.cur = kf
            fid = self._file_node(kf)
            self._refs(kf.tree.root_node, kf, fid, None, {"prefix": "", "guards": [], "routing": False})
            if kf.source_set and kf.source_set in SET_PLATFORM:
                self._mark_platform(kf)
        self._resolve_calls()
        self._hierarchy()
        from ..jvm import spring as spring_mod
        spring_mod.finish(self, kfiles, "kotlin")
        self._emit_http()
        self._link_navs()
        self._manifests(project)
        self._seen_files = [kf.rel for kf in kfiles] + failed
        self.file_report = {"seen": self._seen_files, "parse_failed": failed, "syntax_errors": errs}
        st = dict(self.st)
        st.update({"mode": "heuristic", "files": len(kfiles),
                   "kt_files": sum(1 for kf in kfiles if kf.rel.endswith(".kt")),
                   "declarations": len(self.decls),
                   "seconds": round(time.time() - t0, 2),
                   "timings": {"parse_extract": round(parse_s, 4),
                               "resolve": round(time.time() - t0 - parse_s, 4)}})
        self._exported_stats = st
        project.options["kotlin_plugin"] = self
        project.options["kotlin_files"] = files
        # Exact mode runs after the Java plugin when this tree has .java files, so Kotlin → Java
        # heuristic edges exist before the exact layer replaces the ones the index covers.
        from ..java.plugin import source_files as java_sources
        if not java_sources(project.root, project):
            self._finish_exact(project, files, st)
        return st

    def _finish_exact(self, project: Project, files: list[str], st: dict) -> None:
        if getattr(self, "_exact_done", False):
            return
        self._exact_done = True
        mode = self._exact(project, files)
        st["mode"] = mode
        for k in ("exact_vs_heuristic", "scip_documents", "scip_files", "scip_defs_matched", "scip_defs_unmatched",
                  "scip_defs_unmatched_samples", "scip_property_edges", "scip_references", "scip_refs_external", "java",
                  "scip", "interop_kotlin_to_java", "calls_resolved", "calls_unresolved"):
            if k in self.st:
                st[k] = self.st[k]

    def _exact(self, project: Project, files: list[str]) -> str:
        """The scip-java layer when an index is available (cg_code_graph/plugins/kotlin/exact.py), else heuristic."""
        from .exact import ExactLayer, find_target_indexes, skipped_modules
        from ...platforms import snapshot_confidence, tag_exact_target
        t1 = time.time()
        indexes = find_target_indexes(project, [f for f in files if f.endswith(EXTS)])
        mode = "heuristic"
        info: dict = {}
        per_target = []
        layer = ExactLayer(self)
        for target, path, one in indexes:
            info = dict(one)
            if path is None:
                if target:
                    per_target.append({"target": target, "status": one.get("status")})
                continue
            sst: dict = {}
            before = snapshot_confidence(self.b)
            try:
                if layer.apply(path, sst):
                    mode = "scip"
                    tag_exact_target(self.b, before, target)
                    sk = skipped_modules(one.get("android_modules"), layer.doc_paths)
                    if sk:
                        info["skipped_modules"] = sk
                    if target:
                        per_target.append({"target": target, "path": str(path), "mode": "scip"})
                else:
                    info["status"] = "the SCIP index has no Kotlin documents"
                    if target:
                        per_target.append({"target": target, "status": info["status"]})
            except Exception as e:          # a corrupt / foreign index must not lose the heuristic graph
                info["status"] = f"SCIP import failed ({type(e).__name__}: {e})"
                if target:
                    per_target.append({"target": target, "status": info["status"]})
            for k in ("exact_vs_heuristic", "scip_documents", "scip_files", "scip_defs_matched", "scip_defs_unmatched",
                      "scip_defs_unmatched_samples", "scip_property_edges",
                      "scip_references", "scip_refs_external", "java"):
                if k in sst:
                    self.st[k] = sst[k]
            if sst.get("scip_warning"):
                info["warning"] = sst["scip_warning"]
        if per_target:
            info["per_target"] = per_target
            if mode == "scip":
                info["source"] = "platforms.kotlin_scip"
        info["seconds"] = round(time.time() - t1, 2)
        self.st["scip"] = info
        return mode

    def _jvm_name(self, kf: KFile) -> str:
        m = re.search(rb'@file\s*:\s*JvmName\s*\(\s*"([^"]+)"', kf.src)
        if m:
            return m.group(1).decode()
        return Path(kf.rel).stem + "Kt"

    def _file_node(self, kf: KFile) -> str:
        attrs = {"jvm_name": self._jvm_name(kf)}
        if kf.test:
            attrs["test"] = True
        return self.b.add_node("file", f"kotlin:{kf.rel}", name=kf.rel, file=kf.rel, line=1, lang="kotlin",
                               module=kf.package or None, attrs=attrs)

    def _header(self, kf: KFile):
        for c in kf.tree.root_node.children:
            if c.type == "package_header":
                q = next((x for x in c.children if x.type == "qualified_identifier"), None)
                kf.package = self.t(q) if q else ""
            elif c.type == "import":
                q = next((x for x in c.children if x.type == "qualified_identifier"), None)
                if q is None:
                    continue
                fq = self.t(q)
                alias = next((self.t(x) for x in c.children if x.type == "identifier"), None)
                if self.t(c).rstrip().endswith("*"):
                    kf.star.append(fq)
                else:
                    kf.imports[alias or fq.rsplit(".", 1)[-1]] = fq
            elif c.type == "imports" or c.type == "import_list":
                for x in c.children:
                    if x.type == "import":
                        q = next((y for y in x.children if y.type == "qualified_identifier"), None)
                        if q is not None:
                            fq = self.t(q)
                            kf.imports[fq.rsplit(".", 1)[-1]] = fq

    def _test_framework(self, kf: KFile) -> str | None:
        """The test framework a test file's `@Test` comes from: the explicit `Test` import, else a star import, else
        the first framework import in the file (JUnit 5 > JUnit 4 > kotlin.test > TestNG)."""
        fq = kf.imports.get("Test") or kf.imports.get("ParameterizedTest") or ""
        cands = [fq] if fq else []
        cands += [f + ".*" for f in kf.star]
        cands += list(kf.imports.values())
        for c in cands:
            for prefix, fw in TEST_FRAMEWORKS:
                if c.startswith(prefix):
                    return fw
        return None

    # ------------------------------------------------------------------ pass 1
    def _annotations(self, n) -> tuple[list, set]:
        anns, mods = [], set()
        # tree-sitter-kotlin quirk: annotations right after the package header (no imports) parse as a sibling
        # annotated_expression in front of the declaration
        prev = n.prev_named_sibling
        if prev is not None and prev.type == "annotated_expression" and n.start_point[0] - prev.end_point[0] <= 1:
            for m in re.finditer(r'@([\w.]+)(\s*\((?:[^()]|\([^()]*\))*\))?', self.t(prev)):
                s = re.search(r'"((?:[^"\\]|\\.)*)"', m.group(2) or "")
                anns.append((m.group(1).split(".")[-1], s.group(1) if s else None, m.group(0)))
        for c in n.children:
            if c.type != "modifiers":
                continue
            for m in c.children:
                if m.type == "annotation":
                    txt = self.t(m)
                    mm = re.match(r"@(?:[\w]+:)?([\w.]+)", txt)
                    nm = mm.group(1).split(".")[-1] if mm else txt
                    s = re.search(r'"((?:[^"\\]|\\.)*)"', txt)
                    anns.append((nm, s.group(1) if s else None, txt))
                else:
                    mods.update(self.t(m).split())
        return anns, mods

    def _name_node(self, n):
        x = n.child_by_field_name("name")
        if x is None:
            x = next((c for c in n.children if c.type in ("identifier", "type_identifier", "simple_identifier")), None)
        return x

    def _name(self, n) -> str | None:
        x = self._name_node(n)
        return self.t(x) if x is not None else None

    def _name_line(self, n) -> int:
        x = self._name_node(n)
        return (x if x is not None else n).start_point[0] + 1

    def _decls(self, n, kf: KFile, cls: Decl | None, fn: Decl | None):
        for c in n.children:
            ty = c.type
            if ty == "object_literal":
                self._anon_object(c, kf, cls, fn)
                continue
            if ty in ("class_declaration", "object_declaration", "companion_object"):
                nm = self._name(c) or ("Companion" if ty == "companion_object" else None)
                if not nm:
                    self._decls(c, kf, cls, fn)
                    continue
                fq = f"{cls.fqn}.{nm}" if cls else (f"{kf.package}.{nm}" if kf.package else nm)
                anns, mods = self._annotations(c)
                head = self.t(c).split("{", 1)[0]
                kk = "interface" if re.search(r"\binterface\b", head) else ("object" if ty != "class_declaration" else
                     ("enum" if "enum" in mods else "class"))
                supers = []
                for d in c.children:
                    if d.type == "delegation_specifiers":
                        for ut in d.children:
                            m = re.match(r"\s*([\w.]+)", self.t(ut))
                            if m:
                                supers.append(m.group(1).split(".")[-1])
                key = fq + self._variant(kf, mods)
                types = {}
                for d in c.children:
                    if d.type == "primary_constructor":
                        types.update(self._params(d))
                dc = Decl(f"class:{key}", "class", nm, fq, kf.rel, c.start_point[0] + 1, c.end_point[0] + 1,
                          cls.fqn if cls else None, supers, anns, mods, types=types, test=kf.test,
                          name_line=self._name_line(c))
                self._add_decl(dc, kk)
                body = next((d for d in c.children if d.type in ("class_body", "enum_class_body")), None)
                if kk in ("class", "enum"):
                    for d in c.children:
                        if d.type == "primary_constructor":
                            for cp in d.children:
                                for q in (cp.children if cp.type == "class_parameters" else []):
                                    kw = next((self.t(x) for x in q.children if x.type in ("val", "var")), None)
                                    ids = [x for x in q.children if x.type == "identifier"]
                                    if q.type == "class_parameter" and kw and ids:
                                        self._field(dc, self.t(ids[0]), kw, kf, q)
                if body is not None:
                    for d in body.children:
                        if d.type == "property_declaration":
                            dc.types.update(self._prop_type(d))
                            if not self._prop_kind(d):
                                nm_ = self._name(next((x for x in d.children if x.type == "variable_declaration"), d))
                                if nm_:
                                    self.stored_names.add(nm_)
                                    kw = next((self.t(x).split()[-1] for x in d.children if x.type == "binding_pattern_kind"
                                               or self.t(x) in ("val", "var")), "val")
                                    if kk in ("class", "enum") and not self._is_constant(d, dc):
                                        self._field(dc, nm_, kw, kf, d)
                                    _anns, pmods = self._annotations(d)
                                    if kk == "interface" or "abstract" in pmods:
                                        self.abstract_props[dc.fqn][nm_] = (
                                            dc, nm_, kf.rel, d.start_point[0] + 1, d.end_point[0] + 1, pmods)
                    self._decls(body, kf, dc, None)
                self.stored_names.update(types)
            elif ty == "function_declaration":
                nm = self._name(c)
                if not nm:
                    continue
                anns, mods = self._annotations(c)
                recv = None
                for d in c.children:
                    if d.type == "identifier":
                        break
                    if d.type in ("user_type", "nullable_type"):
                        recv = self.t(d).split("<")[0].rstrip("?")
                fq = self._callable_fqn(kf, cls, nm)
                kind = "method" if cls else "function"
                params = next((d for d in c.children if d.type == "function_value_parameters"), None)
                fparams = self._param_defaults(params)
                dc = Decl(f"{kind}:{fq}{self._variant(kf, mods)}", kind, nm, fq, kf.rel, c.start_point[0] + 1,
                          c.end_point[0] + 1, cls.fqn if cls else None, [], anns, mods, recv,
                          self._params(params) if params is not None else {}, kf.test, self._name_line(c),
                          slots=self._fn_slots(params))
                self._local_types(c, dc.types)
                rt = self._ret_text(c)
                if rt is not None:
                    self.rets[dc.id] = rt if self.rets.get(dc.id, rt) == rt else ""
                if any(dflt for _n, dflt, _f in fparams):
                    self.fn_params[dc.id] = fparams
                self._add_decl(dc, kind)
                self._local_state(dc, kf, c)
                self._local_fns(c, kf, dc)
                body = next((d for d in c.children if d.type == "function_body"), None)
                if body is not None:
                    self._anons_in(body, kf, cls, dc)
            elif ty == "enum_entry" and cls is not None:
                nm = self._name(c)
                if nm:
                    self._value(cls, "enum_case", nm, kf, c)
                body = next((d for d in c.children if d.type == "class_body"), None)
                if body is not None:                 # `GREEN { override fun label() = "g" }`: the enum's members
                    self._decls(body, kf, cls, fn)
            elif ty == "property_declaration" and fn is None and self._prop_kind(c):
                self._prop_decl(c, kf, cls)
                self._anons_in(c, kf, cls, fn)
            elif ty == "property_declaration" and fn is None and self._is_constant(c, cls):
                nm = self._name(next((d for d in c.children if d.type == "variable_declaration"), c))
                if nm:
                    nid = self._value(cls, "constant", nm, kf, c)
                    eq = next((i for i, x in enumerate(c.children) if x.type == "="), None)
                    init = c.children[eq + 1] if eq is not None and eq + 1 < len(c.children) else None
                    if init is not None and init.type == "string_literal":
                        self.const_str[nid] = (self.t(init), kf, cls)
                self._anons_in(c, kf, cls, fn)
            elif ty in ("property_declaration",) and cls is None:
                self._anons_in(c, kf, cls, fn)
            else:
                self._decls(c, kf, cls, fn)

    def _anons_in(self, n, kf: KFile, cls: Decl | None, fn: Decl | None):
        """Anonymous `object : X { }` inside a function body or a property initialiser that `_decls` does not walk."""
        stack = list(n.children)
        while stack:
            c = stack.pop()
            if c.type == "object_literal":
                self._anon_object(c, kf, cls, fn)
                continue
            if c.type in ("class_declaration", "object_declaration", "companion_object"):
                self._decls(c, kf, cls, fn)
                continue
            stack.extend(c.children)

    def _anon_object(self, c, kf: KFile, cls: Decl | None, fn: Decl | None):
        """`object : X { override fun f() }`: `class:<Owner>.1` / `<Owner>.<method>.1`, matching Java anonymous ids."""
        owner = fn.fqn if fn is not None else (cls.fqn if cls is not None else (kf.package or ""))
        self._anon_n[owner] += 1
        nm = str(self._anon_n[owner])
        fq = f"{owner}.{nm}" if owner else nm
        supers = []
        for d in c.children:
            if d.type == "delegation_specifiers":
                for ut in d.children:
                    m = re.match(r"\s*([\w.]+)", self.t(ut))
                    if m:
                        supers.append(m.group(1).split(".")[-1])
            elif d.type in ("constructor_invocation", "user_type"):
                m = re.match(r"\s*([\w.]+)", self.t(d))
                if m:
                    supers.append(m.group(1).split(".")[-1])
        dc = Decl(f"class:{fq}", "class", nm, fq, kf.rel, c.start_point[0] + 1, c.end_point[0] + 1,
                  cls.fqn if cls else None, supers, [], set(), test=kf.test, name_line=c.start_point[0] + 1)
        self._add_decl(dc, "object")
        self.st["anonymous_objects"] += 1
        body = next((d for d in c.children if d.type == "class_body"), None)
        if body is not None:
            self._decls(body, kf, dc, None)

    def _anon_at(self, kf: KFile, n) -> Decl | None:
        line = n.start_point[0] + 1
        for d in self._file_decls(kf):
            if d.kind == "class" and d.line == line and d.name.isdigit():
                return d
        return None

    def _field(self, cls: Decl, nm: str, kw: str, kf: KFile, n):
        """A stored property of a class (`var items = ...`, a constructor `val owner`): `field:<Type>.<name>` (#88)."""
        if nm in self.fields[cls.fqn]:
            return
        a = {"property": "stored", "binding": "var" if kw.endswith("var") else "val"}
        if kf.test:
            a["test"] = True
        fid = self.b.add_node("field", f"{cls.fqn}.{nm}", name=nm, fqn=f"{cls.fqn}.{nm}", file=kf.rel,
                              line=n.start_point[0] + 1, end_line=n.end_point[0] + 1,
                              module=getattr(self.b.nodes.get(cls.id), "module", None), lang="kotlin", attrs=a)
        self.b.add_edge(cls.id, fid, "CONTAINS", kf.rel, n.start_point[0] + 1, EXACT)
        self.fields[cls.fqn][nm] = fid
        self.field_names.add(nm)
        self.st["stored_property_nodes"] += 1

    def _local_state(self, dc: Decl, kf: KFile, c):
        """Compose state held in a local delegate (`var count by remember { mutableIntStateOf(0) }`, `val ui by
        vm.state.collectAsStateWithLifecycle()`): a `field:<function>.<name>` node (`property: state`, `hook`) whose
        reads and writes inside the function are READS_PROP / WRITES_PROP, like React `useState` (#105, #88)."""
        txt = self.t(c)
        if " by " not in txt:
            return
        for m in LOCAL_STATE.finditer(txt):
            nm = m.group(2)
            if nm in self.local_state[dc.id]:
                continue
            hook = next(g for g in m.groups()[2:] if g).split(".")[-1]
            line = c.start_point[0] + 1 + txt.count("\n", 0, m.start(2))
            a = {"property": "state", "hook": hook, "binding": m.group(1), "local": True}
            if kf.test:
                a["test"] = True
            fid = self.b.add_node("field", f"{dc.fqn}.{nm}", name=nm, fqn=f"{dc.fqn}.{nm}", file=kf.rel, line=line,
                                  end_line=line, module=getattr(self.b.nodes.get(dc.id), "module", None), lang="kotlin",
                                  attrs=a)
            self.b.add_edge(dc.id, fid, "CONTAINS", kf.rel, line, EXACT)
            self.local_state[dc.id][nm] = fid
            self.field_names.add(nm)
            self.st["local_state_nodes"] += 1

    def _prop_kind(self, c) -> tuple | None:
        """(property kind, accessors) of a property that runs code when read or written (#89): a custom `get()` /
        `set(value)` (custom), `by lazy { }` (lazy) or another delegate (delegated); None for a stored property."""
        acc = []
        for x in c.children:
            if x.type == "getter":
                acc.append("get")
            elif x.type == "setter":
                acc.append("set")
            elif x.type == "property_delegate":
                acc.append("lazy" if re.match(r"by\s+lazy\b", self.t(x)) else "delegate")
        if not acc:
            return None
        kind = "custom" if ("get" in acc or "set" in acc) else ("lazy" if "lazy" in acc else "delegated")
        return kind, acc

    def _prop_decl(self, c, kf: KFile, cls: Decl | None):
        """`method:<Type>.<name>` (in a class), `function:<package>.<name>` (top level; an extension property keeps
        its receiver, as extension functions do), kotlin_kind property."""
        v = next((x for x in c.children if x.type == "variable_declaration"), None)
        nm = self._name(v) if v is not None else None
        if not nm:
            return
        kind, acc = self._prop_kind(c)
        recv = None
        for d in c.children:
            if d.type == "variable_declaration":
                break
            if d.type in ("user_type", "nullable_type"):
                recv = self.t(d).split("<")[0].rstrip("?")
        anns, mods = self._annotations(c)
        owner = cls.fqn if cls else (kf.package or "")
        fq = f"{owner}.{nm}" if owner else nm
        k = "method" if cls else "function"
        types = {}
        ty = next((x for x in v.children if x.type in ("user_type", "nullable_type")), None)
        dc = Decl(f"{k}:{fq}{self._variant(kf, mods)}", k, nm, fq, kf.rel, c.start_point[0] + 1, c.end_point[0] + 1,
                  cls.fqn if cls else None, [], anns, mods, recv, types, kf.test, self._name_line(v))
        if dc.id in self.decls:
            return
        self.props[dc.id] = {"property": kind, "accessors": acc,
                             "type": self.t(ty).split("<")[0].rstrip("?").split(".")[-1] if ty is not None else None}
        self._add_decl(dc, "property", prop=True)
        self.b.nodes[dc.id].attrs.update(property=kind, accessors=acc)
        self.props_by_name[nm].append(dc)
        if dc.cls:
            self.prop_members[dc.cls][nm].append(dc)
        self.prop_at[(kf.rel, c.start_byte)] = dc
        self.st["property_nodes"] += 1

    def _is_constant(self, c, cls: Decl | None) -> bool:
        """`const val` anywhere; a `val` / `var` of an `object` or `companion object`; a file-level `val` (#84). No
        custom getter (that is computed each read)."""
        if any(x.type == "getter" for x in c.children) or re.search(r"\bget\s*\(", self.t(c).split("=", 1)[0]):
            return False
        _anns, mods = self._annotations(c)
        if "const" in mods:
            return True
        if cls is None:
            vb = next((x for x in c.children if x.type in ("val", "var") or self.t(x) in ("val", "var")), None)
            return vb is not None and self.t(vb) == "val" and any(x.type == "=" for x in c.children)
        return self.b.nodes.get(cls.id) is not None and \
            self.b.nodes[cls.id].attrs.get("kotlin_kind") == "object"

    def _value(self, cls: Decl | None, kind: str, nm: str, kf: KFile, n):
        """An enum entry (`enum_case:<Enum>.<NAME>`) or a constant (`constant:<Type>.<NAME>`; a companion object's
        is its class's, as code names it: `K.A`; `constant:<package>.<NAME>` at file level): the node USES_VALUE
        edges point at (#84). Not a call target."""
        owner = cls
        if cls is not None and cls.name == "Companion" and cls.cls:
            owner = self.classes.get(cls.cls) or cls
        ofq = owner.fqn if owner is not None else (kf.package or "")
        fq = f"{ofq}.{nm}" if ofq else nm
        key = f"{fq}@{cls.id.split('@', 1)[1]}" if cls is not None and "@" in cls.id else fq
        line = n.start_point[0] + 1
        nid = self.b.add_node(kind, key, name=nm, fqn=fq, file=kf.rel, line=line, end_line=n.end_point[0] + 1,
                              module=(fq.rsplit(".", 1)[0] if "." in fq else None), lang="kotlin",
                              attrs={"test": True} if kf.test else {})
        if cls is not None:
            self.b.add_edge(cls.id, nid, "CONTAINS", kf.rel, line, EXACT)
        self.values[owner.fqn if owner is not None else f"pkg:{kf.package}"].setdefault(nm, nid)
        self.value_fq.setdefault(fq, nid)
        return nid

    def _const_id(self, expr: str, kf: KFile, cls: Decl | None) -> str | None:
        """The constant `NAME` / `Obj.NAME` / `a.b.Obj.NAME` names, seen from a class (its own and its companion's
        constants) in file kf: imports, then the file's package."""
        expr = expr.strip()
        if not re.fullmatch(r"[A-Za-z_][\w.]*", expr):
            return None
        if "." in expr:
            tgt, nm = expr.rsplit(".", 1)
            t = self.classes.get(tgt) or (self._class_of(tgt, kf) if "." not in tgt and tgt[:1].isupper() else None)
            if t is not None:
                if t.name == "Companion" and t.cls:
                    t = self.classes.get(t.cls) or t
                return self.values.get(t.fqn, {}).get(nm)
            return self.value_fq.get(expr)
        c = cls
        while c is not None:                       # own constants, then those of the enclosing classes
            if c.name == "Companion" and c.cls:
                c = self.classes.get(c.cls) or c
            vid = self.values.get(c.fqn, {}).get(expr)
            if vid is not None:
                return vid
            c = self.classes.get(c.cls) if c.cls else None
        fq = kf.imports.get(expr)
        if fq:
            return self.value_fq.get(fq)
        vid = self.values.get(f"pkg:{kf.package}", {}).get(expr)
        if vid is not None:
            return vid
        return None

    def _const_id_route(self, expr: str, kf: KFile, cls: Decl | None) -> str | None:
        """Like `_const_id`, then a unique project-wide constant of that name (another Gradle module, no import)."""
        vid = self._const_id(expr, kf, cls)
        if vid is not None:
            return vid
        expr = expr.strip()
        nm = expr.rsplit(".", 1)[-1]
        hits = []
        for names in self.values.values():
            if nm in names:
                hits.append(names[nm])
        hits = list(dict.fromkeys(hits))
        return hits[0] if len(hits) == 1 else None

    def _expand(self, raw: str, kf: KFile, cls: Decl | None, depth: int = 0) -> str:
        """A string literal's source with the `$NAME` / `${Obj.NAME}` of string constants put in (#67:
        `const val TASKS_ROUTE = "$TASKS_SCREEN?$ARG={$ARG}"`); other templates stay for template()."""
        def rep(m):
            expr = m.group(1) if m.group(1) is not None else m.group(2)
            vid = self._const_id(expr, kf, cls) if depth < 4 else None
            got = self.const_str.get(vid) if vid else None
            if got is None:
                return m.group(0)
            body = self._expand(got[0], got[1], got[2], depth + 1)
            return body[3:-3] if body.startswith('"""') else body[1:-1]
        return TEMPLATE.sub(rep, raw)

    def _route_arg(self, args, kf: KFile, decl: Decl | None, named: str | None = None) -> str | None:
        """The route string of `composable(...)` / `navigate(...)`: a string literal (constants in it expanded) or a
        string constant (`Destinations.TASKS_ROUTE`), positional or `route = ...`."""
        if args is None:
            return None
        x = None
        for a in args.children:
            if a.type != "value_argument":
                continue
            kids = [k for k in a.children if k.is_named]
            if a.children and any(k.type == "=" for k in a.children):
                if named and kids and self.t(kids[0]) == named and len(kids) > 1:
                    x = kids[-1]
                    break
                continue
            if x is None and kids:
                x = kids[0]
                if not named:
                    break
        if x is None:
            return None
        cls = self.classes.get(decl.cls) if decl is not None and decl.kind != "class" and decl.cls else \
            (decl if decl is not None and decl.kind == "class" else None)
        if x.type == "string_literal":
            return template(self._expand(self.t(x), kf, cls))
        if x.type in ("identifier", "simple_identifier", "navigation_expression"):
            vid = self._const_id_route(self.t(x), kf, cls)
            got = self.const_str.get(vid) if vid else None
            if got is not None:
                self.st["routes_from_constants"] += 1
                return template(self._expand(got[0], got[1], got[2]))
        built = self._route_expr(self.t(x), kf, decl, cls)
        if built:
            self.st["routes_from_constants"] += 1
            return built
        return None

    def _route_expr(self, text: str, kf: KFile, decl: Decl | None, cls: Decl | None) -> str | None:
        """A non-const route expression: `buildString { append("a"); append("/{id}") }` or `tasksRoute()`."""
        text = (text or "").strip()
        if text.startswith("buildString"):
            parts = re.findall(r'append\s*\(\s*("(?:[^"\\]|\\.)*"|[A-Za-z_][\w.]*)\s*\)', text)
            out = []
            for p in parts:
                if p.startswith('"'):
                    out.append(p[1:-1])
                else:
                    vid = self._const_id_route(p, kf, cls)
                    got = self.const_str.get(vid) if vid else None
                    if not got:
                        return None
                    raw = self._expand(got[0], got[1], got[2])
                    out.append(raw[1:-1] if raw.startswith('"') else raw)
            if out:
                return template('"' + "".join(out) + '"')
        m = re.fullmatch(r"([A-Za-z_]\w*)\s*\((.*)\)", text)
        if m:
            return self._string_fn_result(m.group(1), m.group(2), kf, cls)
        return None

    def _string_fn_result(self, name: str, args: str, kf: KFile, cls: Decl | None) -> str | None:
        fns = [d for d in self.by_name.get(name, []) if d.kind in ("function", "method")]
        if len(fns) != 1:
            return None
        d = fns[0]
        hk = getattr(self, "_kf_by_rel", {}).get(d.file)
        if hk is None:
            return None
        txt = "\n".join(hk.src.decode("utf-8", "replace").split("\n")[d.line - 1:d.end])
        rm = re.search(r'(?:\)\s*(?::\s*String\s*)?=|\breturn)\s*("(?:[^"\\]|\\.)*")', txt)
        if not rm:
            bm = re.search(r"buildString\s*\{([^}]*)\}", txt)
            if bm:
                return self._route_expr("buildString {" + bm.group(1) + "}", hk, d, cls)
            cm = re.search(r'(?:\)\s*(?::\s*String\s*)?=|\breturn)\s*([A-Za-z_][\w.]*)\s*$', txt, re.M)
            if cm:
                vid = self._const_id_route(cm.group(1), hk, self.classes.get(d.cls) if d.cls else None)
                got = self.const_str.get(vid) if vid else None
                return template(self._expand(got[0], got[1], got[2])) if got else None
            return None
        body = rm.group(1)
        # substitute a single String parameter when the call site passed a literal
        pm = re.search(r"\bfun\b[^(]*\(\s*(?:\w+\s+)?(\w+)\s*:\s*String\b", txt)
        am = re.fullmatch(r'\s*("(?:[^"\\]|\\.)*")\s*', args or "")
        if pm and am:
            par, arg = pm.group(1), am.group(1)[1:-1]
            body = re.sub(r"\$\{\s*" + re.escape(par) + r"\s*\}|\$" + re.escape(par) + r"\b", lambda _m: arg, body)
        return template(self._expand(body, hk, self.classes.get(d.cls) if d.cls else None))

    def _callable_fqn(self, kf: KFile, cls: Decl | None, nm: str) -> str:
        """Member `Type.name`, packaged top-level `pkg.name`, or default-package `path/file.kt#name`.

        Files with no `package` declaration share the default package, so two `fun main` would otherwise
        be one node and their edges would fall back to the file.
        """
        if cls:
            return f"{cls.fqn}.{nm}"
        if kf.package:
            return f"{kf.package}.{nm}"
        return f"{kf.rel.replace(chr(92), '/')}#{nm}"

    def _variant(self, kf: KFile, mods: set) -> str:
        return f"@{kf.source_set}" if "actual" in mods and kf.source_set else ""

    def _params(self, n) -> dict:
        out = {}
        for p in (n.children if n is not None else []):
            if p.type in ("parameter", "class_parameter", "class_parameters", "function_value_parameter"):
                if p.type == "class_parameters":
                    out.update(self._params(p))
                    continue
                ids = [c for c in p.children if c.type == "identifier"]
                ty = next((c for c in p.children if c.type in ("user_type", "nullable_type")), None)
                if ids and ty is not None:
                    out[self.t(ids[0])] = self.t(ty).split("<")[0].rstrip("?").split(".")[-1]
        return out

    def _fn_slots(self, n) -> list:
        """Value parameters as (name, arity): arity is the parameter count of a function type, else None."""
        out = []
        for p in (n.children if n is not None else []):
            if p.type == "function_value_parameters":
                return self._fn_slots(p)
            if p.type != "parameter":
                continue
            ids = [c for c in p.children if c.type == "identifier"]
            if not ids:
                continue
            ft = next((c for c in p.children if c.type == "function_type"), None)
            out.append((self.t(ids[0]), self._type_arity(ft) if ft is not None else None))
        return out

    @staticmethod
    def _type_arity(ft) -> int:
        """Parameter count of a function type, ignoring a receiver (`Foo.(Int) -> Unit` counts 1)."""
        ftp = next((c for c in ft.children if c.type == "function_type_parameters"), None)
        if ftp is None:
            return 0
        return sum(1 for c in ftp.children if c.type in ("parameter", "user_type", "function_type", "nullable_type",
                                                         "parenthesized_type"))

    def _local_fns(self, fn, kf: KFile, parent: Decl):
        """A local `fun` is a node of its enclosing function (`::helper` resolves to it) and stays out of call
        resolution by name, so a local never steals a CALLS edge from a top-level function."""
        body = next((c for c in fn.children if c.type == "function_body"), None)
        if body is None:
            return
        stack = list(body.children)
        while stack:
            n = stack.pop()
            if n.type in ("class_declaration", "object_declaration", "companion_object", "object_literal"):
                continue
            if n.type == "function_declaration":
                nm = self._name(n)
                if nm:
                    anns, mods = self._annotations(n)
                    params = next((d for d in n.children if d.type == "function_value_parameters"), None)
                    fq = f"{parent.fqn}.{nm}"
                    dc = Decl(f"function:{fq}{self._variant(kf, mods)}", "function", nm, fq, kf.rel,
                              n.start_point[0] + 1, n.end_point[0] + 1, None, [], anns, mods, None,
                              self._params(params) if params is not None else {}, kf.test, self._name_line(n),
                              slots=self._fn_slots(params))
                    self._add_decl(dc, "function", local_of=parent.id)
                    self._local_fns(n, kf, dc)
                continue
            stack.extend(n.children)

    def _local_types(self, fn, types: dict):
        """`val repo = OrderRepository(..)` / `val api: OrdersApi = ..` in a function body (not in nested classes or
        functions): the local's type, so `repo.save()` binds through it (#96). Parameters win; flow-insensitive."""
        body = next((c for c in fn.children if c.type == "function_body"), None)
        stack = list(body.children) if body is not None else []
        while stack:
            n = stack.pop()
            if n.type in ("class_declaration", "object_declaration", "function_declaration", "object_literal"):
                continue
            if n.type == "property_declaration":
                for k, v in self._prop_type(n).items():
                    types.setdefault(k, v)
            stack.extend(n.children)

    def _prop_type(self, d) -> dict:
        v = next((c for c in d.children if c.type == "variable_declaration"), None)
        if v is None:
            return {}
        ids = [c for c in v.children if c.type == "identifier"]
        ty = next((c for c in v.children if c.type in ("user_type", "nullable_type")), None)
        if ids and ty is not None:
            return {self.t(ids[0]): self.t(ty).split("<")[0].rstrip("?").split(".")[-1]}
        # val api = Retrofit...create(OrdersApi::class.java) / val repo = OrderRepository(...)
        txt = self.t(d)
        m = re.search(r"create\(\s*(\w+)::class", txt) or re.match(r"[^=]*=(?!=)\s*([A-Z]\w*)\s*\(", txt) \
            or re.search(r"\bby\s+lazy\s*(?:\([^)]*\))?\s*\{\s*([A-Z]\w*)\s*\(", txt) \
            or re.match(r"[^=]*=(?!=)\s*(?:mockk|spyk|mock|spy)\s*<\s*([A-Z]\w*)", txt) \
            or re.search(r"\b(?:hiltViewModel|viewModel|viewModels)\s*<\s*([A-Z]\w*)", txt)
        if ids and m:
            return {self.t(ids[0]): m.group(1)}
        return {}

    def _add_decl(self, d: Decl, display_kind: str, prop: bool = False, local_of: str | None = None):
        attrs = {"kotlin_kind": display_kind}
        if d.test:
            attrs["test"] = True
        for a in ("expect", "actual", "suspend", "override", "abstract", "data", "sealed"):
            if a in d.modifiers:
                attrs[a] = True
        if d.receiver:
            attrs["receiver"] = d.receiver
        if d.annotations:
            attrs["annotations"] = [a[0] for a in d.annotations][:12]
        if "#" in (d.fqn or ""):
            pkg = ""                       # default-package top-level function: `file.kt#main`
        else:
            pkg = d.fqn.rsplit(".", 1)[0] if d.fqn and "." in d.fqn else ""
        self.b.add_node(d.kind, d.id.split(":", 1)[1], name=d.name, fqn=d.fqn, file=d.file, line=d.line, end_line=d.end,
                        module=pkg or None, lang="kotlin", attrs=attrs)
        if d.test and d.kind in ("function", "method") and any(a[0] in TEST_ANNOTATIONS for a in d.annotations):
            n = self.b.nodes[d.id]
            n.entry_kind = "test"
            fw = self.test_fw.get(d.file)
            if fw:
                n.attrs["framework"] = fw
            if any(a[0] == "ParameterizedTest" for a in d.annotations):
                n.attrs["parameterized"] = True
        self.decls[d.id] = d
        if local_of:
            # kept out of decls so a local fun does not take over the calls in its body (those stay on the
            # enclosing function, as before) and a `WindowInsets()` constructor is not a call of an outer composable
            self.decls.pop(d.id, None)
            self.b.add_edge(local_of, d.id, "CONTAINS", d.file, d.line, EXACT)
            self.locals.setdefault((d.file, local_of), []).append(d)
            return
        if prop:
            if d.cls:
                self.b.add_edge(f"class:{d.cls}", d.id, "CONTAINS", d.file, d.line, EXACT)
            return
        self.by_name[d.name].append(d)
        if d.kind == "class":
            if "expect" in d.modifiers:
                self.classes[d.fqn] = d     # common code names the `expect` class, not the actual of whichever source
            else:                           # set happened to be read first (#86)
                self.classes.setdefault(d.fqn, d)
            self.class_short[d.name].append(d)
        if d.cls:
            self.members[d.cls][d.name].append(d)
            self.b.add_edge(f"class:{d.cls}", d.id, "CONTAINS", d.file, d.line, EXACT)
        self._decl_facts(d)

    def _decl_facts(self, d: Decl):
        from ..jvm import spring as spring_mod
        spring_mod.mark_entry(self, d)

    # ------------------------------------------------------------------ pass 2
    def _owner_at(self, kf: KFile, line: int) -> Decl | None:
        best = None
        for d in self._file_decls(kf):
            if d.kind != "class" and d.line <= line <= d.end and (best is None or d.end - d.line < best.end - best.line):
                best = d
        return best

    def _file_decls(self, kf: KFile):
        fd = getattr(self, "_fd", None)
        if fd is None:
            fd = self._fd = defaultdict(list)
            for d in self.decls.values():
                fd[d.file].append(d)
        return fd.get(kf.rel, ())

    def _decl_at(self, kf: KFile, n, kinds) -> Decl | None:
        line = n.start_point[0] + 1
        for d in self._file_decls(kf):
            if d.line == line and d.kind in kinds and d.name == self._name(n):
                return d
        return None

    def _refs(self, n, kf: KFile, owner: str, decl: Decl | None, ctx: dict):
        for c in n.children:
            ty = c.type
            if self.values and ty in ("navigation_expression", "identifier"):
                self._value_ref(c, kf, owner, decl)
            if (self.props_by_name or self.field_names) and ty in ("navigation_expression", "identifier"):
                self._prop_ref(c, kf, owner, decl)
            if (self.props_by_name or self.field_names) and ty in (
                    "string_literal", "multiline_string_literal", "interpolation"):
                # `$count` is string_content in a one-line literal and an `interpolation` in `"""..."""`.
                # `${items.size}` / `${cart.total}` are interpolations whose identifier / navigation children
                # are visited below (#235).
                if ty != "interpolation":
                    self._template_idents(c, kf, owner, decl)
            if ty == "property_declaration" and (kf.rel, c.start_byte) in self.prop_at:
                d = self.prop_at[(kf.rel, c.start_byte)]
                self._refs(c, kf, d.id, d, {"prefix": "", "guards": [], "routing": False})
                continue
            if ty == "function_declaration":
                d = self._decl_at(kf, c, ("function", "method"))
                if d is not None:
                    self._fn_facts(d)
                    rctx = {"prefix": "", "guards": [], "routing": (d.receiver or "").split(".")[-1] in ("Route", "Routing")}
                    self._refs(c, kf, d.id, d, rctx)
                    continue
            elif ty in ("class_declaration", "object_declaration", "companion_object"):
                d = self._decl_at(kf, c, ("class",)) if ty != "companion_object" else None
                self._refs(c, kf, d.id if d else owner, d or decl, ctx)
                continue
            elif ty == "object_literal":
                d = self._anon_at(kf, c)
                self._refs(c, kf, d.id if d else owner, d or decl, ctx)
                continue
            elif ty == "callable_reference" or (
                    ty == "navigation_expression" and any(x.type == "::" for x in c.children)):
                self._collect_fnref(c, kf, owner, decl)
            elif ty == "call_expression":
                self._copy_call(c, kf, owner, decl)
                if self._call(c, kf, owner, decl, ctx):
                    continue
            elif ty == "binary_expression":
                m = re.match(r"(composable|entry|dialog|(?:get|post|put|delete|patch|head|options)|[a-z]\w*)\s*<\s*([\w.]+)\s*>",
                             self.t(c))
                if m and m.group(1) not in ("composable", "entry", "dialog", "get", "post", "put", "delete", "patch",
                                            "head", "options") and m.group(1) not in getattr(self, "nav_wrappers", {}):
                    m = None
                lam = next((x for x in c.children if x.type in ("lambda_literal", "annotated_lambda")), None)
                if m and lam is not None and self._typed_block(m.group(1), m.group(2), c, lam, kf, owner, decl, ctx):
                    continue
            self._refs(c, kf, owner, decl, ctx)

    def _call(self, c, kf: KFile, owner: str, decl: Decl | None, ctx: dict) -> bool:
        """Record one call; returns True when it walked the children itself (route / page lambdas)."""
        line = c.start_point[0] + 1
        callee = c.children[0] if c.children else None
        lam = next((x for x in c.children if x.type == "annotated_lambda"), None)
        args = next((x for x in c.children if x.type == "value_arguments"), None)
        targs = None
        if callee is not None and callee.type == "call_expression" and lam is not None:   # f("x") { ... }
            args = next((x for x in callee.children if x.type == "value_arguments"), None)
            targs = next((x for x in callee.children if x.type == "type_arguments"), None)
            callee = callee.children[0] if callee.children else None
        if callee is None:
            return False
        recv, name = None, None
        if callee.type == "identifier":
            name = self.t(callee)
        elif callee.type == "navigation_expression":
            ids = callee.children
            name = self.t(ids[-1]) if ids and ids[-1].type == "identifier" else None
            recv = ids[0] if ids else None
        if not name:
            return False
        sarg = self._first_string(args)
        rtext = self.t(recv) if recv is not None else None
        from ..jvm import spring as spring_mod
        spring_mod.observe_call(self, owner, name, rtext, [sarg] if sarg else [], self.t(c), line, kf.rel, decl,
                                bool(decl.test) if decl is not None else kf.test)
        # ---- Ktor server routing
        if lam is not None and recv is None:
            if name == "routing":
                self._refs(lam, kf, owner, decl, {"prefix": ctx["prefix"], "guards": ctx["guards"], "routing": True})
                return True
            if ctx.get("routing") and name == "route" and sarg is not None:
                self._refs(lam, kf, owner, decl, {**ctx, "prefix": join_path(ctx["prefix"], template(sarg))})
                return True
            if ctx.get("routing") and name == "authenticate":
                g = f"authenticate({template(sarg) if sarg else ''})"
                self._refs(lam, kf, owner, decl, {**ctx, "guards": ctx["guards"] + [g]})
                return True
            if ctx.get("routing") and (name in VERBS or name in KTOR_WS):
                uri = join_path(ctx["prefix"], template(sarg) if sarg is not None else "")
                hid = self._ktor_route(kf, "WS" if name in KTOR_WS else name.upper(), uri, c, owner, ctx)
                self._refs(lam, kf, hid, decl, {**ctx, "routing": False})
                return True
            route = self._route_arg(args, kf, decl, "route") if name in ("composable", "dialog") and targs is None else None
            if route is not None:
                pid = self._page(kf, route, c)
                self._refs(lam, kf, pid, decl, ctx)
                return True
            # composable<Route>(deepLinks = ...) { }, Navigation 3 entry<Key>(metadata = ...) { }, Ktor get<Res>(...) { }
            if targs is not None and self._typed_block(name, self.t(targs).strip("<> "), c, lam, kf, owner, decl, ctx):
                return True
        # a project navigation wrapper called without a trailing lambda: `destination<Route.Sub>(onBack = ..)` (#99)
        if lam is None and recv is None and name in getattr(self, "nav_wrappers", {}):
            ta = next((x for x in c.children if x.type == "type_arguments"), None)
            if ta is None and callee.parent is not None:
                ta = next((x for x in callee.parent.children if x.type == "type_arguments"), None)
            short = _route_type(self.t(ta).strip("<> ")) if ta is not None else ""
            if re.fullmatch(r"[A-Z][\w.]*", short or "") and not (decl is not None and decl.name in self.nav_wrappers
                                                          and short in self._wrapper_tparams):
                pid = self._page(kf, short, c, typed=True)
                self.b.nodes[pid].attrs["wrapper"] = name
                self.st["compose_pages_via_wrapper"] += 1
        # ---- HTTP clients
        if (name in VERBS or name == "request") and recv is not None and re.search(r"(?i)client|http", rtext or ""):
            first = self._first_arg(args)
            hu = self._ktor_url_expr(first, kf, decl) if first is not None else None
            if hu:
                via = first is not None and first.type != "string_literal"
                self.http.append({"src": owner, "method": "GET" if name == "request" else name.upper(),
                                  "url": template(hu), "client": "ktor", "file": kf.rel, "line": line,
                                  **({"via": "url helper"} if via else {})})
                if via:
                    self.st["http_ktor_url_helper"] += 1
            elif first is None and lam is not None:
                # builder block: client.get { url("...") } / client.request { method = HttpMethod.Post; url { path("...") } }
                body = self.t(lam)
                mu = re.search(r'\burl\s*\(\s*("(?:[^"\\]|\\.)*")', body) or \
                    re.search(r'\b(?:path|encodedPath\s*=|appendPathSegments)\s*\(?\s*("(?:[^"\\]|\\.)*")', body)
                mm = re.search(r"\bmethod\s*=\s*HttpMethod\.(\w+)", body)
                hu = None
                if not mu:
                    um = re.search(r'\burl\s*\(\s*([^)]+)\)', body)
                    if um:
                        hu = self._ktor_url_text(um.group(1).strip(), kf, decl)
                    if not hu:
                        # a request-builder helper: client.get { dogs("api/breeds") } with
                        # `fun HttpRequestBuilder.dogs(path: String) { url { takeFrom(BASE); encodedPath = path } }` (#99)
                        for hm in re.finditer(r'\b([a-z]\w*)\s*\(([^)]*)\)', body):
                            hu = self._helper_url(hm.group(0), kf, builder=True)
                            if hu:
                                break
                if mu or hu:
                    verb = mm.group(1).upper() if mm else ("GET" if name == "request" else name.upper())
                    self.http.append({"src": owner, "method": verb, "url": template(hu or mu.group(1)), "client": "ktor",
                                      "file": kf.rel, "line": line, **({"via": "url helper"} if hu else {})})
                    if hu:
                        self.st["http_ktor_url_helper"] += 1
        if name in KTOR_WS_CLIENT and recv is not None and re.search(r"(?i)client|http", rtext or "") and args is not None:
            # Ktor client WebSockets: client.webSocket("ws://h/chat") { } / client.wss(host = .., path = "/chat") { }
            first = self._first_arg(args)
            at = self.t(args)
            pm = re.search(r'\bpath\s*=\s*("(?:[^"\\]|\\.)*")', at)
            raw = self.t(first) if first is not None and first.type == "string_literal" else (pm.group(1) if pm else None)
            if raw is not None:
                self.http.append({"src": owner, "method": "WS", "url": template(raw), "client": "ktor-websockets", "file": kf.rel, "line": line})
                self.st["http_ktor_websockets"] += 1
        if name == "url" and rtext and "Request.Builder" in rtext and sarg is not None:
            whole = c
            while whole.parent is not None and whole.parent.type in ("navigation_expression", "call_expression"):
                whole = whole.parent
            tail = self.t(whole)[len(self.t(c)):]
            m = re.search(r"\.(post|put|delete|patch|head)\s*\(", tail)
            on = self.b.nodes.get(owner)
            body = ""
            if on is not None and on.line:
                lines = kf.src.decode("utf-8", "replace").split("\n")
                body = "\n".join(lines[on.line - 1:(on.end_line or on.line)])
            ws = not m and "newWebSocket(" in body           # the request opens an OkHttp WebSocket in this function
            self.http.append({"src": owner, "method": "WS" if ws else (m.group(1).upper() if m else "GET"), "url": template(self._raw_first(args)),
                              "client": "okhttp-websocket" if ws else "okhttp", "file": kf.rel, "line": line})
        if name == "baseUrl" and args is not None:
            first = self._first_arg(args)
            raw = sarg
            if raw is None and first is not None:
                bc = re.fullmatch(r"(?:[\w.]+\.)?BuildConfig\.(\w+)", self.t(first).strip())
                vals = self.build_config.get(bc.group(1)) if bc else None
                raw = f'"{vals[0]}"' if vals and len(vals) == 1 else None
            if raw is not None:
                base = template(raw)
                self.base_urls.add(base)
                whole = c                  # Retrofit.Builder().baseUrl(X)...build().create(Api::class.java)
                while whole.parent is not None and whole.parent.type in ("navigation_expression", "call_expression",
                                                                         "value_argument", "value_arguments"):
                    whole = whole.parent
                for api in re.findall(r"create\s*\(\s*(\w+)::class", self.t(whole)) + \
                        re.findall(r"create<\s*(\w+)\s*>", self.t(whole)):
                    self.api_base[api].add(base)
        if name == "navigate" and args is not None:
            first = self._first_arg(args)
            route = self._route_arg(args, kf, decl, "route") if first is not None else None
            if first is not None:
                if route is not None:
                    self.navs.append((owner, route, None, kf.rel, line))
                else:
                    # typed: navigate(VaultRoute) / navigate(route = Route.Folder(id), navOptions) (#99): the last
                    # capitalised segment names the destination class, as typed pages are named
                    va = first.parent
                    if va is not None and va.type == "value_argument" and any(k.type == "=" for k in va.children):
                        kids = [k for k in va.children if k.is_named]
                        first = kids[-1] if self.t(kids[0]) == "route" else first
                    typ = _route_type(self.t(first))
                    if typ:
                        self.navs.append((owner, None, typ, kf.rel, line))
        self.calls.append((owner, name, rtext, line, kf, decl, self._accessor(c) if owner in self.props else None))
        dp = self._default_param(c)
        if dp:
            self.call_default[(owner, line, name)] = dp
        if args is not None:
            vas = [x for x in args.children if x.type == "value_argument"]
            named = {self.t(x.children[0]) for x in vas if any(k.type == "=" for k in x.children) and x.children}
            spread = any(self.t(x).lstrip().startswith("*") for x in vas)
            self.call_args[(owner, line, name)] = (None if spread else len(vas) - len(named), named, lam is not None)
        elif lam is not None:
            self.call_args[(owner, line, name)] = (0, set(), True)
        if name[:1].isupper():                      # a constructor or a composable: its branch (#88, #235)
            self.call_branch[(owner, line, name)].append(self._branch(c) or {})
        return False

    def _param_defaults(self, fvp) -> list:
        """[(name, has a default value, function-typed)] per value parameter of a `function_value_parameters` node."""
        out = []
        kids = list(fvp.children) if fvp is not None else []
        for i, p in enumerate(kids):
            if p.type != "parameter":
                continue
            ids = [x for x in p.children if x.type == "identifier"]
            if not ids:
                continue
            ft = any(x.type == "function_type" or (x.type == "nullable_type" and "->" in self.t(x)) for x in p.children)
            out.append((self.t(ids[0]), i + 1 < len(kids) and kids[i + 1].type == "=", ft))
        return out

    def _default_param(self, c) -> str | None:
        """The parameter whose default value holds call `c` (`fun render(gamut: Int = currentGamut())`), else None."""
        x = c
        while x is not None and x.parent is not None:
            p = x.parent
            if p.type == "function_value_parameters":
                prev = x.prev_sibling
                if prev is None or prev.type != "=":
                    return None
                par = prev.prev_sibling
                ids = [y for y in par.children if y.type == "identifier"] if par is not None and par.type == "parameter" else []
                return self.t(ids[0]) if ids else None
            if p.type in ("function_declaration", "lambda_literal", "anonymous_function", "class_body", "function_body"):
                return None
            x = p
        return None

    def _omitted_defaults(self):
        """A call that leaves out a defaulted argument runs the default: an edge from the caller to what the default
        calls, at the call site, with `omits_default` and `default_of` (#212). A call that passes it gets none."""
        if not self._default_edges:
            return
        n = 0
        for owner, tid, rel, line, key in self._default_sites:
            defs = self._default_edges.get(tid)
            params = self.fn_params.get(tid)
            ca = self.call_args.get(key, (0, set(), False))
            if not defs or not params or ca[0] is None:
                continue
            pos, named, trailing = ca
            given = {nm for nm, _d, _f in params[:pos]} | named
            if trailing and params[-1][2]:
                given.add(params[-1][0])
            left = {nm for nm, dflt, _f in params if dflt and nm not in given}
            for label, callee, kind in defs:
                if label in left and callee != owner:
                    self.b.add_edge(owner, callee, kind, rel, line, HEURISTIC, omits_default=label, default_of=tid)
                    n += 1
        if n:
            self.st["default_argument_sites"] = n

    def _branch(self, c) -> dict:
        """The innermost `if` / `else` / `when` entry around a construction or a composable call inside its function
        (#88): attrs.branch (`if (loading)`, `else of if (loading)`, `when Tab.Home`, `else of when (tab)`) and
        attrs.branch_line, so a screen that swaps content under a condition shows it on the edge."""
        x, prev = c.parent, c
        while x is not None and x.type not in ("function_declaration", "class_body", "source_file",
                                                "secondary_constructor", "anonymous_initializer", "getter", "setter"):
            if x.type == "when_entry":
                ch = x.children
                if ch and ch[0].type == "else":
                    w = x.parent
                    subj = next((k for k in w.children if k.type == "when_subject"), None) if w is not None else None
                    lab = "else of when" + (f" {self.t(subj)}" if subj is not None else "")
                else:
                    conds = []
                    for k in ch:
                        if k.type == "->":
                            break
                        if k.type != ",":
                            conds.append(self.t(k))
                    lab = "when " + ", ".join(conds)
                if prev is not ch[0]:
                    return {"branch": re.sub(r"\s+", " ", lab)[:80], "branch_line": x.start_point[0] + 1}
            if x.type == "if_expression":
                ch = x.children
                lp = next((i for i, k in enumerate(ch) if k.type == "("), None)
                rp = next((i for i, k in enumerate(ch) if k.type == ")"), None)
                cond = " ".join(self.t(k) for k in ch[lp + 1:rp]) if lp is not None and rp is not None else ""
                els = next((k for k in ch if k.type == "else"), None)
                inside = rp is not None and prev.start_byte > ch[rp].start_byte
                if inside:
                    lab = ("else of " if els is not None and prev.start_byte > els.start_byte else "") + f"if ({cond})"
                    return {"branch": re.sub(r"\s+", " ", lab)[:80], "branch_line": x.start_point[0] + 1}
            prev, x = x, x.parent
        return {}

    @staticmethod
    def _accessor(c) -> str | None:
        """get / set / lazy / delegate: the part of a property node a call sits in (#89)."""
        a = c.parent
        while a is not None and a.type not in ("property_declaration", "function_declaration", "class_body"):
            if a.type == "getter":
                return "get"
            if a.type == "setter":
                return "set"
            if a.type == "property_delegate":
                return "lazy" if a.children and re.match(r"by\s+lazy\b", a.text.decode("utf-8", "replace")) else "delegate"
            a = a.parent
        return "init" if a is not None and a.type == "property_declaration" else None

    def _prop_ref(self, c, kf: KFile, owner: str, decl: Decl | None):
        """A read (or write) of a property node: `cart.label`, `summary`, `3.asPrice`, `cart.items = x` (#89)."""
        p, pre = c.parent, False
        if c.type == "navigation_expression":
            kids = [x for x in c.children if x.type != "."]
            if len(kids) != 2 or kids[1].type != "identifier":
                return
            nm, recv = self.t(kids[1]), kids[0]
            if any(x.type == "::" for x in c.children):
                return                               # `recv::fn`: a callable reference, not a property read
            if (recv.type == "unary_expression" and len(recv.children) == 2
                    and recv.children[0].type in ("++", "--")):
                pre, recv = True, recv.children[1]   # `--c.n` parses as `(--c).n`
        else:
            if p is None or p.type in ("variable_declaration", "parameter", "class_parameter", "function_value_parameter",
                                       "import", "qualified_identifier", "package_header", "user_type", "type_identifier",
                                       "enum_entry", "function_declaration", "class_declaration", "object_declaration",
                                       "lambda_parameters", "annotation", "constructor_invocation", "label",
                                       "callable_reference"):
                return
            if p.type == "navigation_expression" and p.children and p.children[0] != c:
                return
            if p.type == "value_argument" and c.next_sibling is not None and c.next_sibling.type == "=":
                return
            nm, recv = self.t(c), None
        if nm not in self.props_by_name and nm not in self.field_names:
            return
        if p is not None and p.type == "call_expression" and p.children and p.children[0] == c:
            return                                   # `x.label()`: a call, not a property read
        mode = "read"
        if p is not None and p.type == "assignment" and p.children and p.children[0] == c:
            # `x = v` writes; `x += v` / `x -= v` run the getter and the setter (#105)
            mode = "write" if len(p.children) > 1 and p.children[1].type == "=" else "read_write"
        elif pre or p is not None and p.type == "unary_expression" and any(x.type in ("++", "--") for x in p.children):
            mode = "read_write"                      # `count++` / `--cart.count`
        rv = (recv.type, self.t(recv)) if recv is not None else None     # text now: self.t reads the current file
        if nm in self.props_by_name:
            self.reads.append((owner, nm, rv, c.start_point[0] + 1, kf, decl, mode))
        if nm in self.field_names:
            if mode == "read_write":                 # a stored property read and written in place (#105)
                self.frefs.append((owner, nm, rv, c.start_point[0] + 1, kf, decl, False))
            w = mode != "read"
            if not w and p is not None and p.type == "navigation_expression" and p.children and p.children[0] == c:
                ids = [x for x in p.children if x.type == "identifier"]
                gp = p.parent
                if (len(ids) >= 1 and ids[-1] is not c and self.t(ids[-1]) in KOTLIN_MUTATING and gp is not None
                        and gp.type == "call_expression" and gp.children and gp.children[0] == p):
                    w = "mutating"                   # `items.add(x)` on a MutableList / Set / Map field
                elif (len(ids) >= 1 and ids[-1] is not c and self.t(ids[-1]) == "value" and gp is not None
                        and gp.type == "assignment" and gp.children and gp.children[0] == p):
                    w = "value"                      # `_state.value = x` on a MutableStateFlow / LiveData field
            self.frefs.append((owner, nm, rv, c.start_point[0] + 1, kf, decl, w))

    def _template_idents(self, c, kf: KFile, owner: str, decl: Decl | None):
        """`$count` inside a string (`"$count of $total"`) reads that name (#235). `${count}` and
        `${items.size}` are identifier / navigation nodes inside `interpolation` and are visited on
        their own; `\\$count` is not a template."""
        raw = self.t(c)
        if "$" not in raw:
            return
        base = c.start_point[0]
        for m in re.finditer(r"(?<![\\$])\$([A-Za-z_][A-Za-z0-9_]*)(?!\{)", raw):
            nm = m.group(1)
            if nm not in self.props_by_name and nm not in self.field_names:
                continue
            line = base + raw.count("\n", 0, m.start()) + 1
            if nm in self.props_by_name:
                self.reads.append((owner, nm, None, line, kf, decl, "read"))
            if nm in self.field_names:
                self.frefs.append((owner, nm, None, line, kf, decl, False))

    def _helper_url(self, call_text: str, kf: KFile, builder: bool = False) -> str | None:
        """URL a project helper builds from a literal argument (#99), as a quoted string for `template`:
        `endpoint("items")` with `fun endpoint(p: String) = "$BASE/$p"` (a string result), or with `builder`, a
        request-builder extension `fun HttpRequestBuilder.dogs(path: String) { url { takeFrom("https://x/");
        encodedPath = path } }`. Constants in the helper are expanded; anything else is not followed."""
        m = re.fullmatch(r'\s*([a-z]\w*)\s*\(\s*(.*?)\s*\)\s*', call_text or "", re.S)
        if not m:
            return None
        fns = [d for d in self.by_name.get(m.group(1), []) if d.kind in ("function", "method")]
        if builder:
            fns = [d for d in fns if (d.receiver or "").split(".")[-1].startswith("HttpRequestBuilder")]
        if len(fns) != 1:
            return None
        d = fns[0]
        hk = getattr(self, "_kf_by_rel", {}).get(d.file)
        if hk is None:
            return None
        txt = "\n".join(hk.src.decode("utf-8", "replace").split("\n")[d.line - 1:d.end])
        raw_arg = (m.group(2) or "").strip()
        arg = None
        if re.fullmatch(r'"(?:[^"\\]|\\.)*"', raw_arg):
            arg = raw_arg[1:-1]
        elif raw_arg:
            vid = self._const_id_route(raw_arg, kf, None)
            got = self.const_str.get(vid) if vid else None
            if got:
                exp = self._expand(got[0], got[1], got[2])
                arg = exp[1:-1] if exp.startswith('"') else None
        pm = re.search(r"\bfun\b[^(]*\(\s*(?:\w+\s+)?(\w+)\s*:\s*String\b", txt)
        if not pm:
            # no-arg helper returning a string / template (#99)
            if raw_arg:
                return None
            rm = re.search(r'(?:\)\s*(?::\s*String\s*)?=|\breturn)\s*("(?:[^"\\]|\\.)*")', txt)
            return self._expand(rm.group(1), hk, self.classes.get(d.cls) if d.cls else None) if rm else None
        if arg is None:
            return None
        par = pm.group(1)
        cls = self.classes.get(d.cls) if d.cls else None
        if builder:
            bm = re.search(r'\b(?:takeFrom|url)\s*\(\s*("(?:[^"\\]|\\.)*"|[A-Z_][\w.]*)\s*\)', txt)
            pth = re.search(r"\b(?:encodedPath\s*=|path\s*\(|appendPathSegments\s*\(|appendEncodedPathSegments\s*\()\s*"
                            + re.escape(par) + r"\b", txt)
            if not pth:
                return None
            base = ""
            if bm:
                raw = bm.group(1)
                if not raw.startswith('"'):
                    vid = self._const_id(raw, hk, cls)
                    got = self.const_str.get(vid) if vid else None
                    raw = self._expand(got[0], got[1], got[2]) if got else None
                else:
                    raw = self._expand(raw, hk, cls)
                if raw is None:
                    return None
                base = raw.strip('"')
            return '"' + (base.rstrip("/") + "/" + arg.lstrip("/") if base else arg) + '"'
        rm = re.search(r'(?:\)\s*(?::\s*String\s*)?=|\breturn)\s*("(?:[^"\\]|\\.)*")', txt)
        if not rm:
            return None
        body = re.sub(r"\$\{\s*" + re.escape(par) + r"\s*\}|\$" + re.escape(par) + r"\b", lambda _m: arg, rm.group(1))
        if re.search(r"\$\{?" + re.escape(par) + r"\b", body):
            return None
        return self._expand(body, hk, cls)

    def _ktor_url_expr(self, node, kf: KFile, decl: Decl | None) -> str | None:
        if node is None:
            return None
        if node.type == "string_literal":
            cls = self.classes.get(decl.cls) if decl is not None and decl.cls else None
            return self._expand(self.t(node), kf, cls)
        return self._ktor_url_text(self.t(node), kf, decl)

    def _ktor_url_text(self, text: str, kf: KFile, decl: Decl | None) -> str | None:
        """A Ktor client URL from a helper call, a local / constant, or a template built in this function (#99)."""
        text = (text or "").strip()
        cls = self.classes.get(decl.cls) if decl is not None and decl is not None and decl.cls else (
            decl if decl is not None and decl.kind == "class" else None)
        if text.startswith('"'):
            return self._expand(text, kf, cls)
        hu = self._helper_url(text, kf)
        if hu:
            return hu
        vid = self._const_id_route(text, kf, cls)
        got = self.const_str.get(vid) if vid else None
        if got:
            return self._expand(got[0], got[1], got[2])
        if decl is not None and re.fullmatch(r"[A-Za-z_]\w*", text):
            hk = kf
            src = hk.src.decode("utf-8", "replace")
            body = "\n".join(src.split("\n")[decl.line - 1:decl.end])
            am = re.search(r'\b(?:val|var)\s+' + re.escape(text) + r'\s*(?::\s*String\s*)?=\s*([^\n]+)', body)
            if am:
                rhs = am.group(1).strip().rstrip(";")
                if rhs != text:
                    return self._ktor_url_text(rhs, kf, decl)
        return None

    def _first_arg(self, args):
        if args is None:
            return None
        for a in args.children:
            if a.type == "value_argument":
                for x in a.children:
                    if x.is_named:
                        return x
        return None

    def _first_string(self, args) -> str | None:
        x = self._first_arg(args)
        return self.t(x) if x is not None and x.type == "string_literal" else None

    def _raw_first(self, args) -> str:
        return self._first_string(args) or '""'

    # ------------------------------------------------------------------ framework facts
    def _fn_facts(self, d: Decl):
        anns = {a[0]: a for a in d.annotations}
        cls = self.classes.get(d.cls) if d.cls else None
        # Retrofit interface methods
        for nm, a in anns.items():
            if nm in RETROFIT and a[1] is not None:
                self.http.append({"src": d.id, "method": nm, "url": template('"' + a[1] + '"'), "client": "retrofit",
                                  "file": d.file, "line": d.line, "relative": True,
                                  "iface": (d.cls or "").split(".")[-1]})
            elif nm == "HTTP":
                m = re.search(r'method\s*=\s*"(\w+)"', a[2])
                pm = re.search(r'path\s*=\s*"([^"]*)"', a[2])
                if m and pm:
                    self.http.append({"src": d.id, "method": m.group(1).upper(), "url": template('"' + pm.group(1) + '"'),
                                      "client": "retrofit", "file": d.file, "line": d.line, "relative": True,
                                      "iface": (d.cls or "").split(".")[-1]})
        from ..jvm import spring as spring_mod
        spring_mod.method_route(self, d, "kotlin")

    def _route(self, method: str, uri: str, handler: str | None, file: str, line: int, fw: str, guards: list,
               conf: str) -> str:
        uri = re.sub(r"\{(\w+)(?::[^{}]*)?\}", r"{\1}", uri)          # Spring {id:\d+} -> {id}
        if not uri.startswith("/"):
            uri = "/" + uri
        key = f"{method} {uri}"
        attrs = {"uri": uri, "method": method, "framework": fw}
        if guards:
            attrs["middleware"] = list(dict.fromkeys(guards))
        ek = "websocket" if method == "WS" else "http_route"
        rid = self.b.add_node("route", key, name=key, file=file, line=line, lang="kotlin", entry_kind=ek, attrs=attrs)
        if self.b.nodes[rid].entry_kind is None:
            self.b.nodes[rid].entry_kind = ek
        if handler:
            self.b.add_edge(rid, handler, "ROUTES_TO", file, line, conf)
            self.b.nodes[rid].attrs.setdefault("handler", self.b.nodes[handler].name if handler in self.b.nodes else handler)
        self.st["routes"] += 1
        self.st[f"routes_{fw}"] += 1
        return rid

    def _ktor_route(self, kf: KFile, method: str, uri: str, c, owner: str, ctx: dict) -> str:
        line = c.start_point[0] + 1
        hk = f"{kf.package + '.' if kf.package else ''}<{method} {uri}>@{kf.rel}:{line}"
        hid = self.b.add_node("function", hk, name=f"{method} {uri} handler", fqn=hk, file=kf.rel, line=line,
                              end_line=c.end_point[0] + 1, module=kf.package or None, lang="kotlin",
                              attrs={"lambda": True, "kotlin_kind": "route handler", **({"test": True} if kf.test else {})})
        self._route(method, uri, hid, kf.rel, line, "ktor", ctx["guards"], EXACT)
        norm_uri = _KTOR_PARAM_RE.sub(r"{\1}", uri)
        self.b.add_edge(owner, f"route:{method} {norm_uri}", "REFERENCES_FN", kf.rel,
                        line, EXACT, how="router registration")
        return hid

    def _page(self, kf: KFile, route: str, c, typed: bool = False) -> str:
        line = c.start_point[0] + 1
        key = f"kotlin:{route}"
        pid = self.b.add_node("page", key, name=route, fqn=key, file=kf.rel, line=line, end_line=c.end_point[0] + 1,
                              lang="kotlin", entry_kind="ui_page",
                              attrs={"route": route, "via": "compose-navigation" + (" (typed)" if typed else "")})
        if self.b.nodes[pid].entry_kind is None:
            self.b.nodes[pid].entry_kind = "ui_page"
        self.st["compose_pages"] += 1
        return pid

    def _mark_platform(self, kf: KFile):
        from ...platforms import Cond, _plat_atom, jvm_platforms, mark
        plat = SET_PLATFORM[kf.source_set]
        plats = jvm_platforms((getattr(self, "project", None) and self.project.options.get("config")) or {}) \
            if plat == "jvm" else (plat,)
        tree = ("any", [_plat_atom(p) for p in plats]) if len(plats) > 1 else _plat_atom(plats[0])
        lines = kf.src.count(b"\n") + 1
        mark(self.b, kf.rel, 1, lines, Cond("tree", tree, f"source set {kf.source_set_dir}"))
        self.st["platform_source_set_files"] += 1

    # ------------------------------------------------------------------ resolution
    def _value_ref(self, c, kf: KFile, owner: str, decl: Decl | None):
        """USES_VALUE to an enum entry or constant named for certain (#84): `Color.RED`, `K.A` (a companion's),
        `a.b.MAX`, or a bare `RED` / `MAX` that is imported, of the enclosing class or of the file's package, and not
        a local or parameter of that name."""
        line = c.start_point[0] + 1
        if c.type == "navigation_expression":
            kids = [x for x in c.children if x.type != "."]
            if len(kids) != 2 or kids[1].type != "identifier":
                return
            if any(x.type == "::" for x in c.children):
                return                               # `Type::fn`, not a use of an enum entry
            tgt, nm = self.t(kids[0]), self.t(kids[1])
            vid = None
            if re.fullmatch(r"[A-Za-z_][\w.]*", tgt):
                t = self.classes.get(tgt) or (self._class_of(tgt, kf) if "." not in tgt and tgt[:1].isupper() else None)
                if t is not None:
                    if t.name == "Companion" and t.cls:
                        t = self.classes.get(t.cls) or t
                    vid = self.values.get(t.fqn, {}).get(nm)
                elif "." in tgt:
                    vid = self.value_fq.get(f"{tgt}.{nm}")
            if vid is not None and vid != owner:
                self.b.add_edge(owner, vid, "USES_VALUE", kf.rel, line, EXACT, how="member")
                self.st["value_refs"] += 1
            return
        p = c.parent
        if p is None or p.type in ("variable_declaration", "parameter", "class_parameter", "function_value_parameter",
                                   "import", "qualified_identifier", "package_header", "user_type", "type_identifier",
                                   "enum_entry", "function_declaration", "class_declaration", "object_declaration",
                                   "lambda_parameters", "annotation", "constructor_invocation", "label"):
            return
        if p.type == "navigation_expression" and p.children and p.children[0] != c:
            return
        if p.type == "call_expression" and p.children and p.children[0] == c:
            return
        if p.type == "value_argument" and c.next_sibling is not None and c.next_sibling.type == "=":
            return
        nm = self.t(c)
        cls = self.classes.get(decl.cls) if decl is not None and decl.kind != "class" and decl.cls else \
            (decl if decl is not None and decl.kind == "class" else None)
        if cls is not None and cls.name == "Companion" and cls.cls:
            cls = self.classes.get(cls.cls) or cls
        vid = self.values.get(cls.fqn, {}).get(nm) if cls is not None else None
        how = "own type"
        if vid is None:
            fq = kf.imports.get(nm)
            vid, how = (self.value_fq.get(fq), "import") if fq else (None, how)
        if vid is None and not kf.imports.get(nm):
            vid, how = self.values.get(f"pkg:{kf.package}", {}).get(nm), "package"
            vn = self.b.nodes.get(vid) if vid else None
            if vn is not None and _module_root(vn.file) != _module_root(kf.rel):
                vid = None                   # the same package in another Gradle module is not visible
        if vid is None or vid == owner or self._shadowed(decl, nm, kf, line):
            return
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", nm) and self._in_lambda(c):
            return                           # `testApplication { client }`: a receiver's member may be meant
        self.b.add_edge(owner, vid, "USES_VALUE", kf.rel, line, EXACT, how=how)
        self.st["value_refs"] += 1

    @staticmethod
    def _in_lambda(c) -> bool:
        a = c.parent
        while a is not None and a.type not in ("function_declaration", "class_body", "source_file"):
            if a.type in ("lambda_literal", "annotated_lambda"):
                return True
            a = a.parent
        return False

    def _shadowed(self, decl: Decl | None, nm: str, kf: KFile, line: int) -> bool:
        """A parameter, local `val` / `var`, lambda parameter or destructured name `nm` in the function around `line`."""
        if decl is None or decl.kind == "class":
            return False
        if nm in decl.types:
            return True
        lines = kf.src.decode("utf-8", "replace").split("\n")[decl.line - 1:decl.end]
        return bool(re.search(rf"(?:\b(?:val|var)\s+(?:\([^)]*)?|[(,]\s*|\{{\s*(?:[\w\s,]*,\s*)?){re.escape(nm)}\b\s*(?:[:=),]|->|in\b)",
                              "\n".join(lines)))

    def _shadowed_local(self, decl: Decl | None, nm: str, kf: KFile) -> bool:
        """`_shadowed` for stored-property refs (#88), without its argument-shaped false positives: `{ x = …` (an
        assignment opening a body) and `f(x)` (an argument) do not declare `x`. A parameter / local / lambda parameter
        / destructured name / `for (x in …)` does."""
        if decl is None or decl.kind == "class":
            return False
        if nm in decl.types:
            return True
        body = "\n".join(kf.src.decode("utf-8", "replace").split("\n")[decl.line - 1:decl.end])
        n = re.escape(nm)
        return bool(re.search(rf"\b(?:val|var)\s+(?:\([^)]*?)?\b{n}\b\s*(?:[:=),]|by\b)"   # val x = / val (a, x) = / var x by
                              rf"|\bfor\s*\(\s*(?:\([^)]*?)?\b{n}\b[^)]*?\bin\b"               # for (x in / for ((a, x) in
                              rf"|[(,]\s*{n}\s*:"                                         # (x: T  a parameter
                              rf"|\{{\s*(?:\(?\s*[\w\s,:<>?]*,\s*)?{n}\b\s*(?:,[\w\s,:<>?]*)?\)?\s*->", body))  # { a, x -> / { (a, x) ->

    def _class_of(self, short: str, kf: KFile) -> Decl | None:
        fq = kf.imports.get(short)
        if fq and fq in self.classes:
            return self.classes[fq]
        if kf.package and f"{kf.package}.{short}" in self.classes:
            return self.classes[f"{kf.package}.{short}"]
        cands = self.class_short.get(short) or []
        return cands[0] if len(cands) == 1 else None

    def _member(self, cls: Decl, name: str, depth: int = 0) -> list[Decl]:
        hit = self.members.get(cls.fqn, {}).get(name)
        if hit:
            return hit
        if depth > 6:
            return []
        for s in cls.supers:
            sc = self.classes.get(s) or (self.class_short.get(s) or [None])[0]
            if sc is not None and sc is not cls:
                r = self._member(sc, name, depth + 1)
                if r:
                    return r
        return []

    def _type_members(self, cls: Decl | None, name: str) -> list[Decl]:
        """Instance members of `cls`, then companion members of `cls` and its superclasses (`Sub.make()` -> `Base.make`)."""
        if cls is None:
            return []
        r = [d for d in self._member(cls, name) if d.kind != "class"]
        if r:
            return r
        seen, c = set(), cls
        while c is not None and c.fqn not in seen:
            seen.add(c.fqn)
            host = c
            if c.name == "Companion" and c.cls:
                host = self.classes.get(c.cls) or c
            else:
                comp = self.classes.get(f"{c.fqn}.Companion")
                if comp is not None:
                    hit = [d for d in self._member(comp, name) if d.kind != "class"]
                    if hit:
                        return hit
            nxt = None
            for s in host.supers:
                sc = self.classes.get(s) or (self.class_short.get(s) or [None])[0]
                if sc is not None and sc is not host:
                    nxt = sc
                    break
            c = nxt
        return []

    def _resolve_calls(self):
        self._default_edges, self._default_sites = defaultdict(list), []
        for owner, name, recv, line, kf, decl, acc in self.calls:
            q = self.call_branch.get((owner, line, name)) if name[:1].isupper() else None
            br = q.pop(0) if q else {}
            self._data_access(owner, name, recv, line, kf, decl)
            self._how = self._recv = None
            targets = self._targets(name, recv, kf, decl)
            if not targets:
                self.unresolved_calls.append((owner, name, recv, line, kf, decl))
                self.st["calls_unresolved"] += 1
                continue
            how = {"binding": self._how} if self._how else {}
            if acc:
                how["accessor"] = acc
            # the receiver's class when the member was found on an ancestor: `impact Sub.m` narrows by it (#62)
            if self._recv is not None and any(t.kind != "class" and t.cls and t.cls != self._recv.fqn for t in targets):
                how["recv"] = [self._recv.id]
            if self._how == "candidate":
                how["candidates"] = len(targets)
                self.st["call_candidate_edges"] += len(targets)
            dp = self.call_default.get((owner, line, name))
            da = {"default_arg": dp} if dp else {}
            for t in targets[:MAX_CANDIDATES if self._how == "candidate" else 3]:
                if t.kind == "class":
                    self.b.add_edge(owner, t.id, "INSTANTIATES", kf.rel, line, HEURISTIC, **br, **da)
                    ctor = [m for m in self.members.get(t.fqn, {}).get("init", [])]
                    self.b.add_edge(owner, t.id, "USES_TYPE", kf.rel, line, HEURISTIC, how="constructor call")
                    for m in ctor:
                        self.b.add_edge(owner, m.id, "CALLS", kf.rel, line, HEURISTIC, **da)
                else:
                    composable = br and any(a[0] == "Composable" for a in t.annotations)
                    self.b.add_edge(owner, t.id, "CALLS", kf.rel, line, HEURISTIC, **how, **(br if composable else {}), **da)
                    if self._how != "candidate":
                        self._default_sites.append((owner, t.id, kf.rel, line, (owner, line, name)))
                if dp:
                    self._default_edges[owner].append((dp, t.id, "INSTANTIATES" if t.kind == "class" else "CALLS"))
            self.st["calls_resolved"] += 1
        self._omitted_defaults()
        self._resolve_reads()
        self._resolve_fields()
        self._resolve_copies()
        self._resolve_fnrefs()

    def _collect_fnref(self, c, kf: KFile, owner: str, decl: Decl | None):
        """`recv::fn`, `::fn`, `Type::fn` (not `::class`): a function passed as a value."""
        if c.type == "callable_reference":
            ids = [x for x in c.children if x.type == "identifier"]
            if not ids:
                return
            name = self.t(ids[-1])
            recv, form = None, "unbound"
        else:
            kids = c.children
            i = next((k for k, x in enumerate(kids) if x.type == "::"), None)
            if i is None or i + 1 >= len(kids) or kids[i + 1].type != "identifier":
                return
            name = self.t(kids[i + 1])
            recv = kids[i - 1] if i else None
            form = "recv"
        if name == "class" or not name:
            return
        line = c.start_point[0] + 1
        # overloads share a node id; only the last one stays in `decls`, so the body of an earlier one is
        # walked as the file. The reference still belongs to the function whose range contains it.
        cover = self._covering_fn(kf, line, decl)
        src = cover.id if cover is not None and cover.kind in ("function", "method") else owner
        self.fnrefs.append((src, name, recv, form, line, kf, cover, self._arg_spec(c)))

    def _covering_fn(self, kf: KFile, line: int, fallback: Decl | None) -> Decl | None:
        best = fallback if fallback is not None and fallback.kind in ("function", "method") else None
        seen = set()
        pools = [self.decls.values(), *(self.by_name.values()), *(getattr(self, "locals", {}).values())]
        for pool in pools:
            for d in pool:
                if id(d) in seen or d.kind not in ("function", "method") or d.file != kf.rel:
                    continue
                seen.add(id(d))
                if d.line <= line <= d.end and (best is None or d.end - d.line < best.end - best.line):
                    best = d
        return best

    def _arg_spec(self, node):
        """When the reference is a call argument: (call node, index, parameter name or None)."""
        va = node.parent
        if va is None or va.type != "value_argument":
            return None
        args = va.parent
        if args is None or args.type != "value_arguments":
            return None
        call = args.parent
        if call is None or call.type != "call_expression":
            return None
        index = sum(1 for x in args.children if x.type == "value_argument" and x.start_byte < va.start_byte)
        ids = [x for x in va.children if x.type == "identifier"]
        eq = next((x for x in va.children if x.type == "="), None)
        argname = self.t(ids[0]) if ids and eq is not None and ids[0].start_byte < eq.start_byte else None
        return (call, index, argname)

    def _resolve_fnrefs(self):
        for owner, name, recv, form, line, kf, decl, spec in self.fnrefs:
            self.cur = kf
            arity = self._arg_arity(spec, kf, decl) if spec else None
            targets = self._fn_targets(name, recv, form, kf, decl, arity)
            if not targets:
                self.st["fn_refs_unresolved"] += 1
                continue
            extra = {}
            if len(targets) > 1:
                extra = {"binding": "candidate", "candidates": len(targets)}
            for t in targets:
                if t.id == owner:
                    continue
                self.b.add_edge(owner, t.id, "REFERENCES_FN", kf.rel, line, HEURISTIC, how="callback", **extra)
            self.st["fn_refs"] += 1

    def _arg_arity(self, spec, kf: KFile, decl: Decl | None):
        """Arity of the function-typed parameter this reference is passed to, when every candidate callee agrees."""
        call, index, argname = spec
        callee = call.children[0] if call.children else None
        if callee is None:
            return None
        recv, name = None, None
        if callee.type == "identifier":
            name = self.t(callee)
        elif callee.type == "navigation_expression":
            ids = [x for x in callee.children if x.type not in (".",)]
            if ids and ids[-1].type == "identifier":
                name = self.t(ids[-1])
                recv = self.t(ids[0]) if len(ids) > 1 else None
        if not name:
            return None
        found = []
        for t in self._targets(name, recv, kf, decl):
            if t.kind == "class":
                continue
            if argname:
                hit = next((a for n, a in t.slots if n == argname), "missing")
                if hit == "missing":
                    continue
            elif index < len(t.slots):
                hit = t.slots[index][1]
            else:
                continue
            if hit is not None:
                found.append(hit)
        return found[0] if found and len(set(found)) == 1 else None

    def _fn_targets(self, name: str, recv, form: str, kf: KFile, decl: Decl | None, arity: int | None) -> list[Decl]:
        if form == "unbound":
            cands = list(self._locals_named(name, kf, decl))
            cands += [d for d in self.by_name.get(name, []) if d.kind == "function" and self._fn_in_scope(d, name, kf)]
            if not cands and name[:1].isupper():
                c = self._class_in_scope(name, kf)
                return [c] if c is not None else []
            return self._by_arity(cands, arity, unbound=True)
        ty, bound = self._recv_kind(recv, kf, decl)
        if not ty:
            return []
        short = re.sub(r"[<(].*", "", ty, flags=re.S).rstrip("?! ").split(".")[-1]
        tc = self._class_of(short, kf) if short[:1].isupper() else None
        if bound == "type" and tc is not None and self.b.nodes[tc.id].attrs.get("kotlin_kind") == "object":
            bound = "bound"
        r = []
        if tc is not None:
            r = [d for d in self._member(tc, name) if d.kind != "class"]
        r += self._ext_fns(name, short, kf)
        # a member is in scope with its type; an extension only when the file can see it
        seen, out = set(), []
        for d in r:
            if d.id in seen:
                continue
            if d.kind == "function" and not self._fn_in_scope(d, name, kf):
                continue
            seen.add(d.id)
            out.append(d)
        return self._by_arity(self._same_set(out, kf), arity, unbound=bound != "bound")

    def _by_arity(self, cands: list[Decl], arity: int | None, unbound: bool) -> list[Decl]:
        """Keep callables whose parameter count matches a function-typed parameter. An unbound member or extension
        takes the receiver as its first parameter (`Type::fn`); a bound `recv::fn` does not."""
        if arity is None:
            return cands
        hit = []
        for d in cands:
            if d.kind == "class":
                hit.append(d)
                continue
            extra = 1 if unbound and (d.kind == "method" or d.receiver) else 0
            if len(d.slots) + extra == arity:
                hit.append(d)
        return hit

    def _ext_fns(self, name: str, short: str, kf: KFile) -> list[Decl]:
        return [d for d in self.by_name.get(name, []) if d.kind == "function" and d.receiver
                and d.receiver.rstrip("?").split(".")[-1].split("<")[0] == short and self._fn_in_scope(d, name, kf)]

    def _locals_named(self, name: str, kf: KFile, decl: Decl | None) -> list[Decl]:
        if decl is None:
            return []
        out = []
        for (rel, parent), fns in self.locals.items():
            if rel != kf.rel:
                continue
            if parent == decl.id:
                out += [x for x in fns if x.name == name]
                continue
            p = self.decls.get(parent)
            if p is not None and p.line <= decl.line and decl.end <= p.end:
                out += [x for x in fns if x.name == name]
        return list({x.id: x for x in out}.values())

    def _fn_in_scope(self, d: Decl, name: str, kf: KFile) -> bool:
        if d.file == kf.rel:
            return True
        pkg = d.fqn.rsplit(".", 1)[0] if "." in d.fqn else ""
        if pkg and pkg == kf.package:
            return True
        if kf.imports.get(name) == d.fqn:
            return True
        return any(d.fqn.startswith(s + ".") for s in kf.star)

    def _class_in_scope(self, name: str, kf: KFile) -> Decl | None:
        c = self._class_of(name, kf)
        if c is None:
            return None
        if c.file == kf.rel or kf.imports.get(name) == c.fqn or c.fqn == f"{kf.package}.{name}":
            return c
        if any(c.fqn.startswith(s + ".") for s in kf.star):
            return c
        return None

    def _recv_kind(self, recv, kf: KFile, decl: Decl | None) -> tuple[str | None, str]:
        """(type short name, 'bound' | 'type') of the receiver of a callable reference."""
        if recv is None:
            return None, "bound"
        if recv.type == "parenthesized_expression":
            inner = next((x for x in recv.children if x.is_named), None)
            return self._recv_kind(inner, kf, decl) if inner is not None else (None, "bound")
        if recv.type == "this_expression":
            if decl is not None and decl.receiver and self.t(recv) == "this":
                return decl.receiver.split(".")[-1], "bound"
            cls = self.classes.get(decl.cls) if decl is not None and decl.cls else None
            return (cls.name, "bound") if cls is not None else (None, "bound")
        if recv.type == "super_expression":
            cls = self.classes.get(decl.cls) if decl is not None and decl.cls else None
            return (cls.supers[0], "bound") if cls is not None and cls.supers else (None, "bound")
        if recv.type == "call_expression":
            return self._vm_call_type(recv), "bound"
        if recv.type == "navigation_expression":
            text = self.t(recv)
            if re.fullmatch(r"[A-Z]\w*(?:\.[A-Z]\w*)*", text):
                return text.split(".")[-1], "type"
            return None, "bound"
        if recv.type != "identifier":
            return None, "bound"
        nm = self.t(recv)
        if nm[:1].isupper():
            return nm, "type"
        return self._name_type(nm, kf, decl), "bound"

    def _vm_call_type(self, c) -> str | None:
        callee = c.children[0] if c.children else None
        if callee is None or callee.type != "identifier" or self.t(callee) not in ("hiltViewModel", "viewModel", "viewModels"):
            return None
        targs = next((x for x in c.children if x.type == "type_arguments"), None)
        if targs is None:
            return None
        proj = next((x for x in targs.children if x.type == "type_projection"), None)
        if proj is None:
            return None
        m = re.match(r"\s*([A-Z]\w*)", self.t(proj))
        return m.group(1) if m else None

    def _name_type(self, name: str, kf: KFile, decl: Decl | None) -> str | None:
        """Type of a parameter, constructor property, stored property or local (`hiltViewModel<T>()`, `by viewModel()`)."""
        cls = self.classes.get(decl.cls) if decl is not None and decl.cls else None
        ty = decl.types.get(name) if decl is not None else None
        if ty is None and cls is not None:
            ty = self._field_type(cls, name)
        if ty is None and decl is not None and decl.kind != "class":
            ty = self._local_type(decl, name, kf)
        if ty:
            return re.sub(r"[<(].*", "", ty, flags=re.S).rstrip("?! ").split(".")[-1]
        return None

    def _copy_call(self, c, kf: KFile, owner: str, decl: Decl | None):
        """`state.copy(loading = true)` on a data class: a write of each named field, `via: copy` (#88)."""
        if not self.field_names or not c.children or c.children[0].type != "navigation_expression":
            return
        nav = c.children[0]
        kids = [x for x in nav.children if x.type != "."]
        if len(kids) != 2 or kids[1].type != "identifier" or self.t(kids[1]) != "copy":
            return
        args = next((x for x in c.children if x.type == "value_arguments"), None)
        named = []
        for a in (args.children if args is not None else []):
            if a.type == "value_argument":
                ids = [x for x in a.children if x.type == "identifier"]
                eq = next((x for x in a.children if x.type == "="), None)
                if ids and eq is not None and ids[0].start_byte < eq.start_byte:
                    named.append((self.t(ids[0]), a.start_point[0] + 1))
        if named:
            self.copies.append((owner, (kids[0].type, self.t(kids[0])), named, kf, decl))

    def _resolve_copies(self):
        """A receiver of known type binds `resolved`. Otherwise (`it.copy(...)` in `update { }`) the one data class
        whose fields include every named argument binds `heuristic`, `binding: name`; none or several bind nothing."""
        for owner, (rtype, rt), named, kf, decl in self.copies:
            cls = self.classes.get(decl.cls) if decl is not None and decl.cls else None
            rname = re.sub(r"[?!]", "", rt).split(".")[-1].strip()
            tyname = decl.types.get(rname) if decl is not None else None
            if tyname is None and cls is not None:
                tyname = self._field_type(cls, rname)
            if tyname is None and decl is not None and decl.kind != "class" and rtype == "identifier":
                tyname = self._local_type(decl, rname, kf)
            tc = self._class_of(re.sub(r"[<(].*", "", tyname, flags=re.S).rstrip("?! ").split(".")[-1], kf) if tyname else None
            conf, extra = RESOLVED, {}
            if tc is None:
                want = {n for n, _ in named}
                cands = [k for k, f in self.fields.items() if want <= set(f)
                         and "data" in getattr(self.classes.get(k), "modifiers", set())]
                if len(cands) != 1:
                    self.st["copy_unresolved"] += 1
                    continue
                tc, conf, extra = self.classes.get(cands[0]), HEURISTIC, {"binding": "name"}
            for n, line in named:
                fid = self._field_member(tc, n)
                if fid and fid != owner:
                    self.b.add_edge(owner, fid, "WRITES_PROP", kf.rel, line, conf, receiver=rt[:40], via="copy", **extra)
                    self.st["stored_property_writes"] += 1

    def _field_member(self, cls: Decl | None, name: str, depth: int = 0) -> str | None:
        if cls is None or depth > 6:
            return None
        if name in self.fields.get(cls.fqn, {}):
            return self.fields[cls.fqn][name]
        for s_ in cls.supers:
            sc = self.classes.get(s_) or (self.class_short.get(s_) or [None])[0]
            if sc is not None and sc is not cls:
                r = self._field_member(sc, name, depth + 1)
                if r:
                    return r
        return None

    def _resolve_fields(self):
        """READS_PROP / WRITES_PROP to stored-property field nodes (#88): `x` / `this.x` inside the class (or a
        subclass), `v.x` where the type of `v` is known (a parameter, a property, a local `val v = T(...)`). An
        unknown receiver binds nothing: stored names are far too common."""
        for owner, name, recv, line, kf, decl, write in self.frefs:
            cls = self.classes.get(decl.cls) if decl is not None and decl.cls else (
                decl if decl is not None and decl.kind == "class" else None)
            fid = None
            rt = recv[1] if recv is not None else None
            loc = self.local_state.get(decl.id, {}).get(name) if recv is None and decl is not None else None
            if loc:
                if loc != owner:
                    self.b.add_edge(owner, loc, "WRITES_PROP" if write else "READS_PROP", kf.rel, line, RESOLVED,
                                    receiver="local", **({"via": write} if isinstance(write, str) else {}))
                    self.st["local_state_writes" if write else "local_state_reads"] += 1
                continue
            if recv is None or rt == "this":
                if recv is None and self._shadowed_local(decl, name, kf):
                    continue
                fid = self._field_member(cls, name)
                # `fun Cart.total() = items.size`: the name is the extension receiver's field (#235)
                if fid is None and decl is not None and decl.receiver:
                    rc = self._class_of(decl.receiver.split(".")[-1].strip(), kf)
                    fid = self._field_member(rc, name)
                    if fid is not None and recv is None:
                        rt = decl.receiver.split(".")[-1].strip()
            elif recv[0] in ("identifier", "this_expression") or re.fullmatch(r"[\w.]+", rt or ""):
                rname = rt.split(".")[-1].strip()
                tyname = decl.types.get(rname) if decl is not None else None
                if tyname is None and cls is not None:
                    tyname = self._field_type(cls, rname)
                if tyname is None and decl is not None and decl.kind != "class":
                    tyname = self._local_type(decl, rname, kf)
                if tyname:
                    tc = self._class_of(re.sub(r"[<(].*", "", tyname, flags=re.S).rstrip("?! ").split(".")[-1], kf)
                    fid = self._field_member(tc, name)
            if fid is None or fid == owner:
                self.st["stored_property_refs_unresolved"] += 1
                continue
            shown = rt if recv is None and rt not in (None, "this") else (
                "this" if recv is None or rt == "this" else rt[:40])
            self.b.add_edge(owner, fid, "WRITES_PROP" if write else "READS_PROP", kf.rel, line, RESOLVED,
                            receiver=shown,
                            **({"via": write} if isinstance(write, str) else {}))
            self.st["stored_property_writes" if write else "stored_property_reads"] += 1

    def _local_type(self, decl: Decl, name: str, kf: KFile, depth: int = 0) -> str | None:
        """`val d = Cart(...)` inside the function body: the constructed type of a local; also `val g: Garage<E>`,
        `val g = Garage<E>(..)` and `val e = shop.engine()` through the call chain's declared result (#109)."""
        src = "\n".join(kf.src.decode("utf-8", "replace").split("\n")[decl.line - 1:decl.end])
        m = re.search(r"\b(?:val|var)\s+" + re.escape(name) +
                      r"\s*(?::\s*([A-Z][\w.]*(?:<[^=\n]*?>)?))?\s*=\s*([A-Z][\w.]*(?:<[^=\n(){}]*?>)?)\s*\(", src)
        if m:
            tn = m.group(1) or m.group(2)
            last = re.sub(r"[<(].*", "", tn or "").split(".")[-1]
            if last[:1].isupper():          # `Cart(...)` / `Outer.Inner(...)`, not `Base.make()` (#109)
                return tn
        m = re.search(r"\b(?:val|var)\s+" + re.escape(name) + r"\s*(?::\s*([A-Z][\w.]*(?:<[^=\n]*?>)?)\s*\??)?\s*="
                      r"\s*([^\n;]*)", src)
        if not m:
            return None
        if m.group(1):
            return m.group(1)
        rhs = m.group(2).strip()
        if depth > 2 or not re.fullmatch(
                r"(?:[a-z_][\w]*|[A-Z][\w.]*)(?:\([^()]*\))?(?:\s*[?!]*\.\s*\w+(?:\([^()]*\))?)*", rhs) \
                or rhs.split(".")[0].split("(")[0] == name:
            return None
        if "(" not in rhs and "." not in rhs:
            return None
        c, args = self._expr_type(rhs, kf, decl, depth + 1)
        return (c.name + (f"<{', '.join(args)}>" if args else "")) if c is not None else None

    def _prop_member(self, cls: Decl, name: str, depth: int = 0) -> list[Decl]:
        hit = self.prop_members.get(cls.fqn, {}).get(name)
        if hit:
            return hit
        if depth > 6:
            return []
        for s_ in cls.supers:
            sc = self.classes.get(s_) or (self.class_short.get(s_) or [None])[0]
            if sc is not None and sc is not cls:
                r = self._prop_member(sc, name, depth + 1)
                if r:
                    return r
        return []

    def _ext_props(self, name: str, ty: str) -> list[Decl]:
        return [d for d in self.props_by_name.get(name, []) if d.receiver and d.receiver.split(".")[-1] == ty]

    def _resolve_reads(self):
        """Property reads / writes -> CALLS with `property: read | write`, on the receiver rules of calls (#83): a known
        receiver type binds exactly or not at all; an unknown receiver binds only a name no stored property shares."""
        LIT = {"integer_literal": "Int", "long_literal": "Long", "string_literal": "String", "real_literal": "Double",
               "boolean_literal": "Boolean", "character_literal": "Char"}
        for owner, name, recv, line, kf, decl, mode in self.reads:
            cls = self.classes.get(decl.cls) if decl is not None and decl.cls else (
                decl if decl is not None and decl.kind == "class" else None)
            how, r = None, []
            rt = recv[1] if recv is not None else None
            if recv is None or rt == "this":
                if recv is None and self._shadowed_local(decl, name, kf):
                    continue                         # not `_shadowed`: `{ x = 1` and `f(x)` do not declare `x` (#105)
                if cls is not None:
                    r = self._prop_member(cls, name)
                if not r and decl is not None and decl.receiver:
                    rc = self._class_of(decl.receiver.split(".")[-1], kf)
                    r = self._prop_member(rc, name) if rc is not None else []
                    r = r or self._ext_props(name, decl.receiver.split(".")[-1])
                if not r and recv is None:
                    if cls is not None and (name in cls.types or self._field_type(cls, name)):
                        continue                     # a stored property of the class shadows a top-level one
                    fq = kf.imports.get(name)
                    r = [d for d in self.props_by_name[name] if d.kind == "function" and not d.receiver
                         and (d.fqn == fq if fq else d.fqn == f"{kf.package}.{name}")]
            else:
                rname = re.sub(r"[?!]", "", rt).split(".")[-1].strip()
                tyname = LIT.get(recv[0])
                if recv[0] == "number_literal":
                    tyname = "Long" if rt.rstrip().endswith(("L", "l")) else ("Double" if "." in rt else "Int")
                if tyname is None and decl is not None:
                    tyname = decl.types.get(rname)
                if tyname is None and cls is not None:
                    tyname = self._field_type(cls, rname)
                if tyname is None and rname[:1].isupper():
                    tyname = re.sub(r"\s*[({].*$", "", rname, flags=re.S)
                if tyname is None and rname in self.props_by_name:      # `cart.label.length` style chains
                    pt = {self.props[d.id].get("type") for d in self.props_by_name[rname]} - {None}
                    tyname = pt.pop() if len(pt) == 1 else None
                if tyname:
                    short = re.sub(r"[<(].*", "", tyname, flags=re.S).rstrip("?! ").split(".")[-1]
                    tc = self._class_of(short, kf)
                    r = (self._prop_member(tc, name) if tc is not None else []) or self._ext_props(name, short)
                    if not r and tc is not None:
                        comp = self.classes.get(f"{tc.fqn}.Companion")
                        r = self._prop_member(comp, name) if comp else []
                else:
                    # extension / top-level properties never bind by name: `x.size` is far more often the library's
                    cands = list({d.id: d for d in self.props_by_name[name] if d.cls}.values())
                    if len(cands) == 1 and name not in self.stored_names and len(name) > 3:
                        r, how = cands, "name"
            if mode == "write":
                r = [d for d in r if {"set", "delegate"} & set(self.props[d.id]["accessors"])]
            for t in r[:3]:
                if t.id == owner:
                    continue
                m = mode
                if m == "read_write" and not {"set", "delegate"} & set(self.props[t.id]["accessors"]):
                    m = "read"                       # only the getter is a node's code: the setter is the default
                self.b.add_edge(owner, t.id, "CALLS", kf.rel, line, HEURISTIC, property=m,
                                **({"binding": how} if how else {}))
                self.st[{"read": "property_reads", "write": "property_writes"}.get(m, "property_read_writes")] += 1

    def _ret_text(self, c) -> str | None:
        """`fun f(): Garage<Engine>?` -> 'Garage<Engine>'; `fun f() = Engine(..)` -> 'Engine' (#109)."""
        kids = c.children
        seen_params = False
        for i, x in enumerate(kids):
            if x.type == "function_value_parameters":
                seen_params = True
            elif seen_params and x.type == ":" and i + 1 < len(kids):
                return self.t(kids[i + 1]).rstrip("?! ").strip()
            elif seen_params and x.type == "function_body":
                m = re.match(r"=\s*([A-Z]\w*(?:<[^=\n(){}]*?>)?)\s*\(", self.t(x))
                return m.group(1) if m else None
        return None

    @staticmethod
    def _split_type(txt: str | None) -> tuple[str | None, list]:
        """'Garage<Engine, Map<A, B>>?' -> ('Garage', ['Engine', 'Map'])."""
        if not txt:
            return None, []
        m = re.match(r"\s*([A-Z][\w.]*)\s*(?:<(.*)>)?", txt, re.S)
        if not m:
            return None, []
        args, depth, cur = [], 0, ""
        for ch in (m.group(2) or "") + ("," if m.group(2) else ""):
            if ch in "<([":
                depth += 1
            elif ch in ">)]":
                depth -= 1
            if ch == "," and depth == 0:
                a = re.match(r"\s*(?:out\s+|in\s+)?([A-Z][\w.]*)", cur)
                args.append(a.group(1).split(".")[-1] if a else "")
                cur = ""
            else:
                cur += ch
        return m.group(1).split(".")[-1], args

    def _gparams(self, cls: Decl) -> list[str]:
        cache = self.__dict__.setdefault("_gp_cache", {})
        if cls.id not in cache:
            src = self._ksrc.get(cls.file, b"").decode("utf-8", "replace").split("\n")[cls.line - 1:cls.line + 2]
            m = re.search(r"\b(?:class|interface)\s+" + re.escape(cls.name) + r"\s*<([^>{(]*)>", "\n".join(src))
            cache[cls.id] = [re.split(r"[:\s]", re.sub(r"^\s*(?:out|in|reified)\s+", "", x).strip())[0]
                             for x in m.group(1).split(",")] if m else []
        return cache[cls.id]

    def _full_type(self, where: Decl | None, name: str, ty: str | None) -> str | None:
        """Parameter / property types are kept without their generic arguments; read them back from the declaring
        span (`val garage: Garage<Engine>`, `fun f(g: Garage<Engine>)`) when the stored type is generic there."""
        if where is None or not ty or "<" in ty:
            return ty
        src = "\n".join(self._ksrc.get(where.file, b"").decode("utf-8", "replace").split("\n")[where.line - 1:where.end])
        m = re.search(r"\b" + re.escape(name) + r"\s*:\s*((?:[\w]+\.)*" + re.escape(ty) + r"\s*<[^=\n(){}]*>)", src)
        return m.group(1) if m else ty

    def _as_class(self, txt: str | None, owner: Decl | None, args: list, kf: KFile) -> tuple:
        """A declared type text read on a receiver: a generic parameter of `owner` becomes the receiver's argument."""
        name, targs = self._split_type(txt)
        if name is None:
            return None, []
        if owner is not None:
            gp = self._gparams(owner)
            if name in gp:
                i = gp.index(name)
                name, targs = (args[i] if i < len(args) and args[i] else None), []
                if name is None:
                    return None, []
        c = self._class_of(name, kf)
        return c, targs

    def _expr_type(self, txt: str, kf: KFile, decl: Decl | None, depth: int = 0) -> tuple:
        """The project class of a receiver expression (`shop.engine()`, `Garage<E>(e).get()`, `makeShop().engine()`,
        `repo.items.first()`), with its generic arguments; (None, []) when a step is not known (#109)."""
        if depth > 3 or not txt:
            return None, []
        segs, d, cut, q = [], 0, 0, False
        t = txt.strip()
        for i, ch in enumerate(t):
            if ch == '"':
                q = not q
            if q:
                continue
            if ch in "([{<" and not (ch == "<" and not t[cut:i].strip()[:1].isupper()):
                d += 1
            elif ch in ")]}>" and d > 0:
                d -= 1
            elif ch == "." and d == 0:
                segs.append(t[cut:i])
                cut = i + 1
        segs.append(t[cut:])
        segs = [x.strip().rstrip("?!").strip() for x in segs]
        cls = self.classes.get(decl.cls) if decl is not None and decl.cls else None
        cur, args = None, []
        for i, seg in enumerate(segs):
            m = re.match(r"^([A-Za-z_]\w*)\s*(<[^=\n(){}]*?>)?\s*(\(|\{)?", seg)
            if not m:
                return None, []
            ident, ga, called = m.group(1), m.group(2), m.group(3)
            if i == 0:
                if ident == "this":
                    cur = cls
                elif ident[:1].isupper():
                    cur = self._class_of(ident, kf)
                    args = self._split_type(ident + (ga or ""))[1]
                elif called:
                    ds = self._type_members(cls, ident) if cls is not None else []
                    if not ds:
                        ds = [x for x in self.by_name.get(ident, []) if x.kind == "function"]
                    rets = {self.rets.get(x.id) for x in ds}
                    if len(rets) != 1 or not next(iter(rets)):
                        return None, []
                    cur, args = self._as_class(next(iter(rets)), None, [], kf)
                else:
                    ty = (self._full_type(decl, ident, decl.types.get(ident)) if decl is not None else None) or \
                        (self._full_type(cls, ident, self._field_type(cls, ident)) if cls is not None else None) or \
                        (self._local_type(decl, ident, kf, depth + 1) if decl is not None and decl.kind != "class" else None)
                    cur, args = self._as_class(ty, None, [], kf)
                if cur is None:
                    return None, []
                continue
            owner = cur
            if called:
                ds = self._type_members(cur, ident)
                rets = {self.rets.get(x.id) for x in ds}
                if len(rets) != 1 or not next(iter(rets)):
                    return None, []
                dcls = self.classes.get(ds[0].cls) if ds[0].cls else cur
                cur, args = self._as_class(next(iter(rets)), dcls, args, kf)
            else:
                ty = self._full_type(cur, ident, self._field_type(cur, ident))
                cur, args = self._as_class(ty, owner, args, kf)
            if cur is None:
                return None, []
        return cur, args

    def _targets(self, name: str, recv: str | None, kf: KFile, decl: Decl | None) -> list[Decl]:
        cls = self.classes.get(decl.cls) if decl is not None and decl.cls else None
        if recv is None or recv == "this":
            if cls is not None:
                r = [d for d in self._member(cls, name) if d.kind != "class"]
                if r:
                    self._recv = cls
                    return self._same_set(r, kf)
            if decl is not None and decl.receiver:                         # extension function: members of its receiver
                rc = self._class_of(decl.receiver.split(".")[-1], kf)
                if rc is not None:
                    r = self._member(rc, name)
                    if r:
                        return r
            if name[:1].isupper():
                c = self._class_of(name, kf)
                if c is not None and c.cls and kf.imports.get(name) != c.fqn and c.fqn != f"{kf.package}.{name}" \
                        and not (decl is not None and (decl.cls or "").startswith(c.cls)):
                    # a nested class (`AppResumeScreenData.SendScreen`) is not visible by its bare name outside its
                    # outer class unless imported: `SendScreen(..)` is then a composable function of that name (#99)
                    fn = [d for d in self.by_name.get(name, []) if d.kind == "function"]
                    if fn:
                        c = None
                if c is not None:
                    return [c]
            fq = kf.imports.get(name)
            if fq:
                r = [d for d in self.by_name.get(name, []) if d.fqn == fq and d.kind == "function"]
                if r:
                    return r
            same = [d for d in self.by_name.get(name, []) if d.kind == "function" and d.fqn == f"{kf.package}.{name}"
                    and "actual" not in d.modifiers]
            if same:
                return same
            cands = [d for d in self.by_name.get(name, []) if d.kind == "function" and "actual" not in d.modifiers]
            return cands if len(cands) == 1 else []
        rname = re.sub(r"[?!]", "", recv).split(".")[-1].strip()
        tyname = None
        if decl is not None:
            tyname = decl.types.get(rname)
        if tyname is None and cls is not None:
            tyname = self._field_type(cls, rname)
        if tyname is None and ("." in recv.strip("?!") or "(" in recv or rname[:1].islower()):
            tc, _args = self._expr_type(recv, kf, decl)          # `shop.engine().run()`, a local from a call (#109)
            if tc is not None:
                r = self._member(tc, name)
                if r:
                    self._recv = tc
                    return self._same_set(r, kf)
        if tyname is None and rname[:1].isupper():
            tyname = re.sub(r"\s*[({].*$", "", rname, flags=re.S)     # `WishController().add(x)`: a WishController
        if tyname:
            tc = self._class_of(tyname, kf)
            if tc is not None:
                r = self._type_members(tc, name)
                if r:
                    self._recv = tc
                    return self._same_set(r, kf)
                return []
            short = re.sub(r"[<(].*", "", tyname, flags=re.S).rstrip("?! ").split(".")[-1]
            if len(short) > 1 and short[:1].isupper() and not self.class_short.get(short):
                # a library type (`DataStoreFactory.create(...)`, `Headers.build { }`, `client: HttpClient`): a known
                # receiver type binds exactly or not at all (#83), never by name to a project method
                self.st["calls_library_receiver"] += 1
                return []
        # unknown receiver: the name decides. One method of that name is a `name` binding; several (on up to
        # MAX_CANDIDATES classes) are `candidate` edges to each (#83 item 6): kept, never a confident edge, left out
        # of divergence and flagged by `cg tests` / impact
        cands = list({d.id: d for d in self.by_name.get(name, []) if d.kind == "method"
                      and "actual" not in d.modifiers}.values())
        if not cands or len(name) <= 3:
            return []
        if len(cands) > MAX_CANDIDATES:
            self.st["calls_too_ambiguous"] += 1
            return []
        self._how = "name" if len(cands) == 1 else "candidate"
        return cands

    @staticmethod
    def _same_set(cands: list[Decl], kf: KFile) -> list[Decl]:
        """Members of an `expect` class and its `actual`s share one name (#86): code in a platform source set calls the
        member of its own `actual`, common code the `expect` one; an `actual` from another platform's set never."""
        if len(cands) < 2 or not any("actual" in d.modifiers for d in cands):
            return cands
        same = [d for d in cands if d.file == kf.rel]
        if same:
            return same
        own = [d for d in cands if "actual" in d.modifiers and kf.source_set and d.id.endswith(f"@{kf.source_set}")]
        return own or [d for d in cands if "actual" not in d.modifiers] or cands

    def _link_property_overrides(self):
        """`override val` with a property node implements or overrides the base property (#105).

        An interface or abstract `val` with no accessor has no node until some override has one. The edge is
        IMPLEMENTED_BY from an interface property and OVERRIDDEN_BY from an abstract or open property.
        """
        for d in list(self.decls.values()):
            if d.id not in self.props or "override" not in d.modifiers or not d.cls:
                continue
            cls = self.classes.get(d.cls)
            if cls is None:
                continue
            base = self._nearest_base_prop(cls, d.name)
            if base is None or base.id == d.id:
                continue
            iface = self.b.nodes[f"class:{base.cls}"].attrs.get("kotlin_kind") == "interface" if base.cls else False
            abstract = "abstract" in (base.modifiers or [])
            ek = "IMPLEMENTED_BY" if iface else "OVERRIDDEN_BY"
            if not iface and not abstract and "open" not in (base.modifiers or []) and base.id not in self.props:
                continue
            self.b.add_edge(base.id, d.id, ek, d.file, d.line, HEURISTIC)

    def _nearest_base_prop(self, cls: Decl, name: str):
        seen = set()
        stack = list(cls.supers)
        while stack:
            s = stack.pop(0)
            sc = self.classes.get(s) or (self.class_short.get(s) or [None])[0]
            if sc is None or sc.fqn in seen or sc is cls:
                continue
            seen.add(sc.fqn)
            hit = self.prop_members.get(sc.fqn, {}).get(name)
            if hit:
                return hit[0]
            noted = self.abstract_props.get(sc.fqn, {}).get(name)
            if noted:
                return self._materialize_abstract_prop(*noted)
            stack.extend(sc.supers)
        return None

    def _materialize_abstract_prop(self, cls: Decl, name: str, rel: str, line: int, end: int, mods) -> Decl:
        existing = self.prop_members.get(cls.fqn, {}).get(name)
        if existing:
            return existing[0]
        fq = f"{cls.fqn}.{name}"
        dc = Decl(f"method:{fq}", "method", name, fq, rel, line, end, cls.fqn, [], [], set(mods), None, {},
                  False, line)
        self.props[dc.id] = {"property": "abstract", "accessors": [], "type": None}
        self._add_decl(dc, "property", prop=True)
        self.b.nodes[dc.id].attrs.update(property="abstract", accessors=[])
        self.props_by_name[name].append(dc)
        self.prop_members[cls.fqn][name].append(dc)
        self.st["property_nodes"] += 1
        self.st["abstract_property_nodes"] = self.st.get("abstract_property_nodes", 0) + 1
        return dc

    def _field_type(self, cls: Decl, name: str, depth=0):
        if name in cls.types:
            return cls.types[name]
        if cls.cls and depth < 4 and cls.cls in self.classes:
            return self._field_type(self.classes[cls.cls], name, depth + 1)
        return None

    def _hierarchy(self):
        for d in list(self.decls.values()):
            if d.kind != "class":
                continue
            for s in d.supers:
                sc = self.classes.get(s) or (self.class_short.get(s) or [None])[0]
                if sc is None:
                    if s in WORKER_BASES:
                        self._entry_class(d, "queue_job", f"{s} subclass")
                    continue
                kind = "IMPLEMENTS" if self.b.nodes[sc.id].attrs.get("kotlin_kind") == "interface" else "EXTENDS"
                self.b.add_edge(d.id, sc.id, kind, d.file, d.line, HEURISTIC)
                for nm, ms in self.members.get(d.fqn, {}).items():
                    for base in self.members.get(sc.fqn, {}).get(nm, []):
                        for m in ms:
                            ek = "IMPLEMENTED_BY" if kind == "IMPLEMENTS" or "abstract" in base.modifiers else "OVERRIDDEN_BY"
                            self.b.add_edge(base.id, m.id, ek, m.file, m.line, HEURISTIC)
        self._link_property_overrides()
        # expect -> actual
        for d in list(self.decls.values()):
            if "actual" in d.modifiers:
                base = self.decls.get(d.id.split("@")[0])
                if base is not None and "expect" in base.modifiers:
                    self.b.add_edge(base.id, d.id, "IMPLEMENTED_BY", d.file, d.line, EXACT, how="expect/actual")
                    self.st["expect_actual"] += 1

    def _entry_class(self, d: Decl, kind: str, why: str):
        n = self.b.nodes[d.id]
        n.entry_kind = n.entry_kind or kind
        n.attrs["entry_reason"] = why
        for nm, ms in self.members.get(d.fqn, {}).items():
            if LIFECYCLE.match(nm):
                for m in ms:
                    self.b.add_edge(d.id, m.id, "REFERENCES_FN", m.file, m.line, EXACT, how="framework lifecycle")
        self.st[f"entries_{kind}"] += 1

    # ------------------------------------------------------------------ typed navigation / resources
    _NAV_WRAPPER = re.compile(r"\bfun\s*<\s*reified\s+(\w+)\b[^>]*>\s*NavGraphBuilder\s*\.\s*(\w+)\s*\(")

    def _nav_wrappers(self, kfiles: list[KFile]) -> dict:
        """Project wrappers around typed Compose Navigation destinations (#99): `inline fun <reified T : Any>
        NavGraphBuilder.composableWithPushTransitions(...) { this.composable<T>(...) { .. } }`. A call
        `composableWithPushTransitions<VaultRoute> { }` is then a typed page like `composable<VaultRoute> { }`."""
        out = {}
        self._wrapper_tparams = set()
        cands = []                                   # (wrapper name, type parameter, body text)
        for kf in kfiles:
            if b"NavGraphBuilder" not in kf.src:
                continue
            txt = kf.src.decode("utf-8", "replace")
            for m in self._NAV_WRAPPER.finditer(txt):
                nxt = self._NAV_WRAPPER.search(txt, m.end())
                if m.group(2) not in ("composable", "dialog", "entry"):
                    cands.append((m.group(2), m.group(1), txt[m.end():nxt.start() if nxt else len(txt)]))
        changed = True
        while changed:                               # wrappers of wrappers (`internalDestination<T>` -> `composableWithX<T>`)
            changed = False
            for name, tp, body in cands:
                if name in out:
                    continue
                for k in re.finditer(r"\b(\w+)\s*<\s*" + re.escape(tp) + r"\s*>", body):
                    kind = k.group(1) if k.group(1) in ("composable", "dialog") else out.get(k.group(1))
                    if kind:
                        out[name] = kind
                        self._wrapper_tparams.add(tp)
                        changed = True
                        break
        if out:
            self.st["compose_nav_wrappers"] = len(out)
        return out

    def _typed_block(self, name: str, typ: str, c, lam, kf: KFile, owner: str, decl: Decl | None, ctx: dict) -> bool:
        """`composable<Route>(...) { }` / Navigation 3 `entry<Key> { }` as typed pages; Ktor type-safe resources
        `get<Articles> { }` inside routing as routes (path from the @Resource class)."""
        short = typ.split(".")[-1].split("<")[0].strip()
        if not re.fullmatch(r"[A-Z]\w*", short or ""):
            return False
        if name in ("composable", "entry", "dialog") or name in getattr(self, "nav_wrappers", {}):
            short = _route_type(typ) or short       # nested destinations keep their outer class: `VaultUnlockRoute.Standard`
            if decl is not None and decl.name in self.nav_wrappers and short in getattr(self, "_wrapper_tparams", ()):
                return False                     # composable<T> inside the wrapper itself
            pid = self._page(kf, short, c, typed=True)
            if name not in ("composable", "entry", "dialog"):
                self.b.nodes[pid].attrs["wrapper"] = name
                self.st["compose_pages_via_wrapper"] += 1
            self._refs(lam, kf, pid, decl, ctx)
            return True
        if name in VERBS and ctx.get("routing"):
            path = self._resource_path(short, kf)
            if path is None:
                return False
            hid = self._ktor_route(kf, name.upper(), join_path(ctx["prefix"], path), c, owner, ctx)
            self.st["routes_ktor_resources"] += 1
            self._refs(lam, kf, hid, decl, {**ctx, "routing": False})
            return True
        return False

    def _resource_path(self, short: str, kf: KFile, depth: int = 0) -> str | None:
        """Path of a Ktor @Resource class; a `parent` property typed with another resource prefixes it."""
        cls = self._class_of(short, kf)
        if cls is None or depth > 6:
            return None
        ann = next((a for a in cls.annotations if a[0] == "Resource"), None)
        if ann is None or ann[1] is None:
            return None
        path = template('"' + ann[1] + '"')
        ptype = cls.types.get("parent")
        if ptype:
            pp = self._resource_path(ptype.split(".")[-1].rstrip("?"), kf, depth + 1)
            if pp is not None:
                return join_path(pp, path)
        if cls.cls and depth == 0 and not path.startswith("/"):      # nested class of a resource without `parent`
            outer = self.classes.get(cls.cls)
            pp = self._resource_path(outer.name, kf, depth + 1) if outer else None
            if pp is not None:
                return join_path(pp, path)
        return path

    # ------------------------------------------------------------------ Gradle buildConfigField
    def _build_config(self, root: Path, files: list[str]) -> dict[str, list[str]]:
        """String buildConfigField values of the Gradle build files (`buildConfigField("String", "BASE_URL",
        "\\"https://...\\"")`): Retrofit `baseUrl(BuildConfig.BASE_URL)` resolves through them."""
        out: dict[str, list[str]] = defaultdict(list)
        cands = [f for f in files if f.endswith(("build.gradle.kts",))]
        for d in {Path(f).parent for f in files if f.endswith(".kt")}:
            for up in [d, *d.parents][:8]:
                g = up / "build.gradle"
                if (root / g).is_file():
                    cands.append(str(g))
        rx = re.compile(r'buildConfigField\s*\(?\s*["\']String["\']\s*,\s*["\'](\w+)["\']\s*,\s*'
                        r'(?:"\\"([^"\\]*)\\""|\'"([^"\']*)"\')')
        for f in sorted(set(cands)):
            try:
                txt = (root / f).read_text(errors="replace")
            except OSError:
                continue
            for m in rx.finditer(txt):
                v = m.group(2) if m.group(2) is not None else m.group(3)
                if v not in out[m.group(1)]:
                    out[m.group(1)].append(v)
        return dict(out)

    # ------------------------------------------------------------------ Spring Data / Exposed tables
    def _data_models(self, kfiles: list[KFile]):
        self.exposed: dict[str, str] = {}     # Exposed table object short name -> table
        rx_tab = re.compile(r"\bobject\s+(\w+)\s*:\s*(?:[\w.]+\.)?" + EXPOSED_TABLES + r"(?:<[^>]*>)?\s*\(\s*(?:name\s*=\s*)?"
                            r"(\"[^\"]*\")?")
        for kf in kfiles:
            txt = kf.src.decode("utf-8", "replace")
            if "Table" in txt and "exposed" in txt:
                for m in rx_tab.finditer(txt):
                    name = m.group(2).strip('"') if m.group(2) else re.sub(r"Table$", "", m.group(1))
                    self.exposed[m.group(1)] = name or m.group(1)
        from ..jvm import spring as spring_mod
        spring_mod.index_kotlin_repos(self, kfiles)

    def _table(self, name: str, via: str) -> str:
        tid = self.b.add_node("table", name, lang="sql", attrs={"inferred": True, "via": via})
        return tid

    def _data_access(self, owner: str, name: str, recv: str | None, line: int, kf: KFile, decl: Decl | None):
        if not (self.repos or self.exposed):
            return
        kind = "WRITES_TABLE" if DATA_WRITE.match(name) else "READS_TABLE" if DATA_READ.match(name) else None
        if kind is None:
            return
        rname = re.sub(r"[?!]", "", recv).split(".")[-1].strip() if recv else None
        if rname in self.exposed:                                       # Users.selectAll() / Users.insert { }
            self.b.add_edge(owner, self._table(self.exposed[rname], "exposed"), kind, kf.rel, line, RESOLVED,
                            via=f"exposed {name}")
            self.st["table_access_exposed"] += 1
            return
        from ..jvm import spring as spring_mod
        spring_mod.repository_access(self, owner, name, recv, line, kf.rel, decl)

    def _emit_http(self):
        bases = sorted(self.base_urls)
        base = bases[0] if len(bases) == 1 else None
        for r in self.http:
            url = r["url"]
            own = self.api_base.get(r.get("iface") or "")
            base = sorted(own)[0] if own and len(own) == 1 else (bases[0] if len(bases) == 1 else None)
            if r.get("relative") and base and not re.match(r"^[a-zA-Z][\w+.-]*://", url):
                bo, bp = split_url(base)
                origin, path = bo, (join_path(bp, url) if not url.startswith("/") else url)
            else:
                origin, path = split_url(url)
            okind = "api" if origin is None or (base and origin == split_url(base)[0]) else (
                "unknown" if origin.startswith("{") else "other")
            key = f"{r['method']} {path}" if okind in ("api", "unknown") else f"{r['method']} {origin}{path}"
            nid = self.b.add_node("http", key, key, fqn=key, lang="kotlin",
                                  attrs={"method": r["method"], "path": path, "client": r["client"], "origin": origin,
                                         "origin_kind": okind})
            self.b.add_edge(r["src"], nid, "HTTP_CALLS", r["file"], r["line"], HEURISTIC if okind != "api" else EXACT,
                            client=r["client"], url=url, origin=origin, **({"via": r["via"]} if r.get("via") else {}))
            self.st[f"http_{r['client']}"] += 1

    def _link_navs(self):
        from ...link import match_path
        pages = [(nid, n.attrs.get("route")) for nid, n in self.b.nodes.items() if n.kind == "page" and n.lang == "kotlin"]
        for owner, route, typ, file, line in self.navs:
            hits = []
            loose = False
            for nid, pr in pages:
                if typ is not None:
                    if pr == typ:
                        hits.append(nid)
                elif route is not None and pr is not None:
                    ok, _ = match_path("/" + route.split("?")[0].lstrip("/"), "/" + pr.split("?")[0].lstrip("/"))
                    if ok:
                        hits.append(nid)
            if not hits and typ is not None:
                # `navigate(Standard)` with the nested class imported, or the page written that way: the one page
                # whose last segment matches
                last = typ.split(".")[-1]
                cand = [nid for nid, pr in pages if pr and pr.split(".")[-1] == last and
                        ("." not in typ or "." not in pr)]
                hits, loose = (cand, True) if len(cand) == 1 else ([], False)
            for h in hits[:2]:
                self.b.add_edge(owner, h, "NAVIGATES_TO", file, line, EXACT if len(hits) == 1 and not loose else HEURISTIC)
                self.st["navigations"] += 1

    # ------------------------------------------------------------------ AndroidManifest.xml
    def _manifests(self, project: Project):
        ns = "{http://schemas.android.com/apk/res/android}"
        rules = path_rules(project, "kotlin")
        for dp, dn, fn in os.walk(project.root):
            rd = os.path.relpath(dp, project.root).replace(os.sep, "/")
            rd = "" if rd == "." else rd
            dn[:] = rules.prune(rd, dn, dot=True)
            if "AndroidManifest.xml" not in fn:
                continue
            rel = f"{rd}/AndroidManifest.xml" if rd else "AndroidManifest.xml"
            if TEST_PATH.search(rel):
                continue
            try:
                root = ET.parse(os.path.join(dp, "AndroidManifest.xml")).getroot()
            except (ET.ParseError, OSError):
                continue
            pkg = root.get("package") or self._gradle_namespace(Path(dp))
            app = root.find("application")
            if app is None:
                continue
            for kind_tag, entry in (("activity", "ui_page"), ("activity-alias", "ui_page"), ("service", "listener"),
                                    ("receiver", "listener"), ("provider", "listener")):
                for el in app.findall(kind_tag):
                    nm = el.get(ns + "name") or el.get(ns + "targetActivity")
                    if not nm:
                        continue
                    fq = (pkg + nm) if nm.startswith(".") and pkg else (nm if "." in nm else f"{pkg}.{nm}" if pkg else nm)
                    d = self.classes.get(fq) or ((self.class_short.get(fq.split(".")[-1]) or [None])
                                                  if len(self.class_short.get(fq.split(".")[-1]) or []) == 1 else [None])[0]
                    if d is None:
                        self.st["manifest_unresolved"] += 1
                        continue
                    self._entry_class(d, entry, f"AndroidManifest <{kind_tag}>")
                    self.b.nodes[d.id].attrs["android_component"] = kind_tag
                    for data in el.iter("data"):
                        scheme, host = data.get(ns + "scheme"), data.get(ns + "host")
                        path = data.get(ns + "path") or data.get(ns + "pathPrefix") or data.get(ns + "pathPattern") or ""
                        if not scheme and not host:
                            continue
                        route = f"{scheme or '*'}://{host or '*'}{path}"
                        pid = self.b.add_node("page", f"kotlin:deeplink:{route}", name=route, file=rel, lang="kotlin",
                                              entry_kind="ui_page", attrs={"route": route, "via": "android deep link",
                                                                           "activity": d.fqn})
                        self.b.add_edge(pid, d.id, "ROUTES_TO", rel, None, EXACT)
                        self.st["deep_links"] += 1

    def _gradle_namespace(self, d: Path) -> str | None:
        for up in (d, d.parent, d.parent.parent, d.parent.parent.parent):
            for g in ("build.gradle.kts", "build.gradle"):
                f = up / g
                if f.is_file():
                    m = re.search(r"namespace\s*=?\s*[\"']([\w.]+)[\"']", f.read_text(errors="replace"))
                    if m:
                        return m.group(1)
        return None
