"""Shared-primitive and reusable-helper discovery (`cg primitives` / MCP `primitives`).

Ranks high-centrality helpers, wrappers, UI components, stores and base classes
from graph fan-in: distinct calling files / modules and call / import / render /
extends edges. Category tags come from node kinds, structural edges and
path / name metadata. Ranking and filters are deterministic.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .core.store import GraphStore
from .query import CALL_LIKE

DEFAULT_LIMIT = 20
DEFAULT_MIN_CALLERS = 2
PACK_LIMIT = 8
PACK_MIN_CALLERS = 2

PRIMITIVE_KINDS = frozenset({
    "function", "method", "class", "component", "composable", "store",
    "constructor", "struct", "type", "interface", "trait",
})
_SKIP_KINDS = frozenset({"module", "file", "package", "crate", "mod", "field", "test"})
_TEST_DIRS = frozenset({
    "tests", "test", "spec", "specs", "__tests__", "testing", "testdata",
})

FANIN_EDGES = tuple(dict.fromkeys(list(CALL_LIKE) + [
    "IMPORTS", "USES_TYPE", "REFERENCES_TYPE", "INSTANTIATES", "REFERENCES",
    "INJECTS", "EXTENDS", "IMPLEMENTS", "USES_TRAIT",
]))

CATEGORIES = (
    "http_api", "ui_component", "state_store", "db_query",
    "auth", "formatting", "utility",
)
_CATEGORY_ALIASES = {
    "http": "http_api", "api": "http_api", "http_api": "http_api",
    "fetch": "http_api", "client": "http_api", "request": "http_api",
    "ui": "ui_component", "component": "ui_component", "modal": "ui_component",
    "dialog": "ui_component", "ui_component": "ui_component",
    "store": "state_store", "state": "state_store", "state_store": "state_store",
    "db": "db_query", "sql": "db_query", "query": "db_query",
    "database": "db_query", "db_query": "db_query",
    "auth": "auth", "login": "auth", "session": "auth", "permission": "auth",
    "format": "formatting", "formatting": "formatting", "i18n": "formatting",
    "util": "utility", "utility": "utility", "helper": "utility",
}

_HTTP_EDGES = frozenset({"HTTP_CALLS", "MATCHES_ROUTE", "SENDS_TO"})
_DB_EDGES = frozenset({
    "READS_TABLE", "WRITES_TABLE", "READS_COLUMN", "WRITES_COLUMN",
    "MAPS_TO_TABLE", "USES_CONNECTION",
})
_AUTH_EDGES = frozenset({"USES_MIDDLEWARE", "CREDENTIAL_FROM", "AUTHORIZES_CHANNEL"})
_UI_EDGES = frozenset({"RENDERS", "USES_COMPOSABLE", "NAVIGATES_TO"})
_STORE_EDGES = frozenset({"USES_STORE"})
_FORMAT_EDGES = frozenset({"USES_I18N", "HAS_RESOLUTION"})

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]+")
_HTTP_TOKENS = frozenset({
    "http", "https", "api", "fetch", "axios", "request", "client", "endpoint",
    "rest", "rpc", "graphql", "webhook",
})
_UI_TOKENS = frozenset({
    "modal", "dialog", "drawer", "popup", "toast", "button", "form", "widget",
    "component", "view", "screen", "layout",
})
_STORE_TOKENS = frozenset({"store", "state", "redux", "pinia", "zustand", "atom"})
_DB_TOKENS = frozenset({
    "query", "sql", "db", "database", "repo", "repository", "dao", "orm",
    "model", "table", "select", "insert",
})
_AUTH_TOKENS = frozenset({
    "auth", "login", "logout", "session", "permission", "guard", "token",
    "credential", "oauth", "jwt", "acl", "rbac", "password",
})
_FORMAT_TOKENS = frozenset({
    "format", "fmt", "pretty", "stringify", "slug", "currency", "locale",
    "i18n", "translate", "parse", "serialize", "datetime", "timezone",
})
_UTIL_PATH = frozenset({
    "util", "utils", "utility", "utilities", "helper", "helpers", "lib",
    "shared", "common", "support", "core",
})


def _norm(path: str | None) -> str:
    return (path or "").replace("\\", "/").lstrip("./")


def _is_test_path(path: str | None) -> bool:
    rel = _norm(path)
    if not rel:
        return False
    parts = rel.split("/")
    if any(p in _TEST_DIRS for p in parts[:-1] or parts):
        return True
    name = parts[-1].lower()
    return (
        name.startswith("test_") or name.endswith("_test.py") or name.endswith("_test.go")
        or name.endswith("_test.rs") or ".spec." in name or ".test." in name
        or name.endswith("test.java") or name.endswith("tests.swift")
        or name.endswith("test.kt") or name.endswith("_spec.rb")
    )


def _under_path(file: str | None, scope: str | None) -> bool:
    if not scope:
        return True
    rel = _norm(file)
    want = _norm(scope).rstrip("/")
    if not want or want == ".":
        return True
    return rel == want or rel.startswith(want + "/")


def _module_of(file: str | None, module: str | None) -> str:
    if module:
        return str(module)
    rel = _norm(file)
    if not rel:
        return "."
    if "/" not in rel:
        return "."
    return rel.split("/", 1)[0]


def _attrs(raw) -> dict:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _tokens(*parts: str | None) -> set[str]:
    out: set[str] = set()
    for part in parts:
        if not part:
            continue
        text = str(part).replace("\\", "/").replace("-", "_").replace(".", "_").replace("/", "_")
        spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
        for tok in _TOKEN.findall(spaced):
            out.add(tok.lower())
            if "_" in tok:
                out.update(p.lower() for p in tok.split("_") if p)
    return out


def _split_csv(value) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple, set)):
        items = []
        for v in value:
            items.extend(_split_csv(v))
        return items
    return [p.strip() for p in str(value).split(",") if p.strip()]


def normalize_category(value: str | None) -> str | None:
    if not value:
        return None
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return _CATEGORY_ALIASES.get(key, key)


def _exported(name: str, attrs: dict, import_files: int, fan_in_files: int) -> bool:
    if attrs.get("exported") is True:
        return True
    vis = str(attrs.get("visibility") or attrs.get("access") or attrs.get("export") or "").lower()
    if vis in ("public", "pub", "export", "exported"):
        return True
    if vis in ("private", "protected", "internal", "fileprivate"):
        return False
    if name.startswith("_") and not name.startswith("__"):
        return False
    if import_files:
        return True
    return fan_in_files >= 1 and not name.startswith("_")


def infer_categories(kind: str, name: str, file: str | None, fqn: str | None,
                     out_edges: set[str], in_edges: set[str]) -> list[str]:
    """Category tags from kind, edges, and path / name tokens. Deterministic order."""
    tags: list[str] = []
    toks = _tokens(name)
    parts = [p.lower() for p in _norm(file).split("/") if p]
    dirs = set(parts[:-1])
    stem = Path(parts[-1]).stem.lower() if parts else ""
    stem_toks = _tokens(stem)

    def add(tag: str) -> None:
        if tag not in tags:
            tags.append(tag)

    if kind in ("component", "composable", "page") or (in_edges & _UI_EDGES) or (out_edges & _UI_EDGES):
        add("ui_component")
    elif toks & _UI_TOKENS or stem_toks & _UI_TOKENS or dirs & {
            "components", "component", "ui", "views", "widgets"}:
        add("ui_component")

    if kind == "store" or (in_edges & _STORE_EDGES) or (out_edges & _STORE_EDGES):
        add("state_store")
    elif toks & _STORE_TOKENS or dirs & {"stores"}:
        add("state_store")

    if out_edges & _HTTP_EDGES or in_edges & {"HTTP_CALLS", "MATCHES_ROUTE"}:
        add("http_api")
    elif (toks | stem_toks) & _HTTP_TOKENS or dirs & {"api", "clients", "client"}:
        add("http_api")

    if out_edges & _DB_EDGES:
        add("db_query")
    elif (toks | stem_toks) & _DB_TOKENS or dirs & {"db", "database", "repositories", "models", "dao"}:
        add("db_query")

    if (out_edges | in_edges) & _AUTH_EDGES:
        add("auth")
    elif (toks | stem_toks) & _AUTH_TOKENS or dirs & {"auth", "security", "session"}:
        add("auth")

    if out_edges & _FORMAT_EDGES:
        add("formatting")
    elif (toks | stem_toks) & _FORMAT_TOKENS or dirs & {"format", "fmt", "i18n", "locale"}:
        add("formatting")

    if not tags:
        if kind in ("function", "method", "class", "constructor") and (
                dirs & _UTIL_PATH or stem_toks & _UTIL_PATH
                or "utility" in toks or "helper" in toks or "util" in toks):
            add("utility")
        elif kind in ("function", "method"):
            add("utility")
    return tags


def _sig_line(st: GraphStore, row: dict, roots: list[str] | None = None,
              repos: list[str] | None = None) -> str:
    from .pack import _sig_line as pack_sig, _source_roots
    roots = roots or _source_roots(st, None)
    if repos is None:
        repos = list((st.meta() or {}).get("repos") or [])
    return pack_sig(st, row, roots, repos)


def _load_nodes(st: GraphStore) -> dict[str, dict]:
    rows = st.q(
        "SELECT id, kind, name, fqn, file, line, end_line, module, lang, attrs "
        "FROM nodes ORDER BY id")
    out = {}
    for r in rows:
        out[r["id"]] = {
            "id": r["id"], "kind": r["kind"], "name": r["name"], "fqn": r["fqn"],
            "file": _norm(r["file"]), "line": r["line"], "end_line": r["end_line"],
            "module": r["module"], "lang": r["lang"], "attrs": _attrs(r["attrs"]),
        }
    return out


def discover(st: GraphStore, *, path: str | None = None, kind: str | list | None = None,
             category: str | None = None, query: str | None = None,
             limit: int = DEFAULT_LIMIT, min_callers: int = DEFAULT_MIN_CALLERS,
             include_tests: bool = False, root: str | None = None) -> dict:
    """Rank shared primitives. Deterministic: fan-in files, edges, exported, name, id."""
    try:
        limit_n = int(limit)
    except (TypeError, ValueError):
        limit_n = DEFAULT_LIMIT
    try:
        min_n = int(min_callers)
    except (TypeError, ValueError):
        min_n = DEFAULT_MIN_CALLERS
    if min_n < 0:
        raise ValueError("min_callers must be >= 0")
    kinds = {k.strip() for k in _split_csv(kind)} if kind else set()
    unknown = kinds - PRIMITIVE_KINDS
    if unknown:
        raise ValueError("unknown kind: " + ", ".join(sorted(unknown)))
    cat = normalize_category(category) if category else None
    if cat and cat not in CATEGORIES:
        raise ValueError("unknown category: " + str(category)
                         + " (use " + ", ".join(CATEGORIES) + ")")
    qtext = (query or "").strip().lower()
    scope = _norm(path) if path else None
    from .pack import _source_roots
    roots = _source_roots(st, root)
    repos = list((st.meta() or {}).get("repos") or [])

    nodes = _load_nodes(st)
    kinds_sql = ",".join("?" * len(FANIN_EDGES))
    edge_rows = st.q(
        f"SELECT e.src, e.dst, e.kind, src.file AS src_file, src.module AS src_module, "
        f"src.kind AS src_kind, dst.file AS dst_file, dst.kind AS dst_kind "
        f"FROM edges e "
        f"JOIN nodes src ON src.id = e.src "
        f"JOIN nodes dst ON dst.id = e.dst "
        f"WHERE e.kind IN ({kinds_sql})",
        FANIN_EDGES)

    caller_files: dict[str, set[str]] = defaultdict(set)
    caller_modules: dict[str, set[str]] = defaultdict(set)
    edge_count: dict[str, int] = defaultdict(int)
    import_files: dict[str, set[str]] = defaultdict(set)
    in_kinds: dict[str, set[str]] = defaultdict(set)
    out_kinds: dict[str, set[str]] = defaultdict(set)

    for r in edge_rows:
        src_f, dst_f = _norm(r["src_file"]), _norm(r["dst_file"])
        if not include_tests and (_is_test_path(src_f) or _is_test_path(dst_f)):
            continue
        if r["src_kind"] in _SKIP_KINDS or r["dst_kind"] in _SKIP_KINDS:
            # still record outgoing kinds for category inference on the source
            if r["src"] in nodes:
                out_kinds[r["src"]].add(r["kind"])
            continue
        if r["src"] in nodes:
            out_kinds[r["src"]].add(r["kind"])
        dst = r["dst"]
        if dst not in nodes:
            continue
        in_kinds[dst].add(r["kind"])
        if src_f:
            caller_files[dst].add(src_f)
            caller_modules[dst].add(_module_of(src_f, r["src_module"]))
        edge_count[dst] += 1
        if r["kind"] == "IMPORTS" and src_f:
            import_files[dst].add(src_f)

    # Outgoing non-fan-in edges still matter for category tags (HTTP, tables, i18n).
    extra = st.q(
        "SELECT src, kind FROM edges WHERE kind IN ("
        "'HTTP_CALLS','MATCHES_ROUTE','SENDS_TO','READS_TABLE','WRITES_TABLE',"
        "'READS_COLUMN','WRITES_COLUMN','MAPS_TO_TABLE','USES_CONNECTION',"
        "'USES_MIDDLEWARE','CREDENTIAL_FROM','AUTHORIZES_CHANNEL','RENDERS',"
        "'USES_COMPOSABLE','USES_STORE','USES_I18N','HAS_RESOLUTION','CONNECTS_TO')")
    for r in extra:
        if r["src"] in nodes:
            out_kinds[r["src"]].add(r["kind"])

    ranked: list[dict] = []
    for nid, node in nodes.items():
        if node["kind"] not in PRIMITIVE_KINDS:
            continue
        if kinds and node["kind"] not in kinds:
            continue
        if not include_tests and _is_test_path(node["file"]):
            continue
        if not _under_path(node["file"], scope):
            continue
        files_n = len(caller_files.get(nid) or ())
        if files_n < min_n:
            continue
        cats = infer_categories(
            node["kind"], node["name"] or "", node["file"], node.get("fqn"),
            out_kinds.get(nid) or set(), in_kinds.get(nid) or set())
        if cat and cat not in cats:
            continue
        exported = _exported(node["name"] or "", node["attrs"],
                             len(import_files.get(nid) or ()), files_n)
        ranked.append({
            "id": nid,
            "name": node["name"],
            "fqn": node.get("fqn"),
            "kind": node["kind"],
            "file": node["file"],
            "line": node["line"],
            "module": node.get("module") or _module_of(node["file"], None),
            "lang": node.get("lang"),
            "fan_in": files_n,
            "fan_in_files": files_n,
            "fan_in_modules": len(caller_modules.get(nid) or ()),
            "fan_in_edges": int(edge_count.get(nid) or 0),
            "exported": exported,
            "categories": cats,
            "caller_files": sorted(caller_files.get(nid) or ()),
        })

    ranked.sort(key=lambda r: (
        -r["fan_in_files"], -r["fan_in_edges"], -int(r["exported"]),
        r.get("file") or "", r.get("line") or 0, r.get("name") or "", r["id"],
    ))

    # Query matches name / path / kind / categories; signatures are attached after the cut
    # unless a query is present, in which case signatures are filled for remaining rows.
    if qtext:
        kept = []
        for row in ranked:
            row["signature"] = _sig_line(st, row, roots, repos)
            blob = " ".join([
                row.get("name") or "", row.get("fqn") or "", row.get("file") or "",
                row.get("kind") or "", row.get("signature") or "",
                " ".join(row.get("categories") or []),
            ]).lower()
            if qtext in blob:
                kept.append(row)
        ranked = kept
    total = len(ranked)
    if limit_n > 0:
        ranked = ranked[:limit_n]
    if not qtext:
        for row in ranked:
            row["signature"] = _sig_line(st, row, roots, repos)

    return {
        "path": scope,
        "kind": sorted(kinds) if kinds else None,
        "category": cat,
        "query": query or None,
        "limit": limit_n,
        "min_callers": min_n,
        "total": total,
        "count": len(ranked),
        "primitives": ranked,
    }


def for_area(st: GraphStore, files: list[str] | None, *, limit: int = PACK_LIMIT,
             min_callers: int = PACK_MIN_CALLERS, root: str | None = None) -> list[dict]:
    """Compact primitives defined in the directories of `files` (pack hint)."""
    dirs: list[str] = []
    seen: set[str] = set()
    for f in files or []:
        rel = _norm(f)
        if not rel:
            continue
        parent = str(Path(rel).parent).replace("\\", "/")
        key = rel if parent in (".", "") else parent
        if key not in seen:
            seen.add(key)
            dirs.append(key)
    found: list[dict] = []
    ids: set[str] = set()
    scopes = dirs or [None]
    for scope in scopes:
        res = discover(st, path=scope, limit=0, min_callers=min_callers, root=root)
        for row in res["primitives"]:
            if row["id"] in ids:
                continue
            ids.add(row["id"])
            found.append(row)
    found.sort(key=lambda r: (
        -r["fan_in_files"], -r["fan_in_edges"], -int(r["exported"]),
        r.get("file") or "", r.get("line") or 0, r.get("name") or "", r["id"],
    ))
    if limit > 0:
        found = found[:limit]
    return found


def compact_line(row: dict) -> str:
    cats = ",".join(row.get("categories") or []) or "-"
    exp = "exported" if row.get("exported") else "local"
    loc = f"{row.get('file') or '?'}:{row.get('line') or '?'}"
    sig = (row.get("signature") or "").strip()
    head = (f"{row.get('name')}  {row.get('kind')}  {loc}  "
            f"fan_in={row.get('fan_in_files', 0)} "
            f"modules={row.get('fan_in_modules', 0)} "
            f"edges={row.get('fan_in_edges', 0)}  {exp}  [{cats}]")
    return head + (f"\n  {sig}" if sig else "")


def render(res: dict) -> str:
    bits = [
        f"path={res.get('path') or '-'}",
        f"kind={','.join(res['kind']) if res.get('kind') else '-'}",
        f"category={res.get('category') or '-'}",
        f"query={res.get('query') or '-'}",
        f"min_callers={res.get('min_callers')}",
    ]
    lines = ["# primitives", "scope: " + "  ".join(bits)]
    rows = res.get("primitives") or []
    if not rows:
        lines.append("(none)")
    for i, row in enumerate(rows, 1):
        lines.append(f"{i}. {compact_line(row)}")
    extra = int(res.get("total") or 0) - len(rows)
    if extra > 0:
        lines.append(f"… {extra} more (--limit 0 for all)")
    return "\n".join(lines)


def to_json(res: dict) -> str:
    payload = dict(res)
    # caller_files can be long; keep them for agents that want the evidence.
    return json.dumps(payload, indent=1, default=str)


def format_result(res: dict, fmt: str = "text") -> str:
    if (fmt or "text") == "json":
        return to_json(res)
    return render(res)
