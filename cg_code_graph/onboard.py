"""Compact graph-generated repo orientation (`cg onboard` / MCP `onboard`).

Produces a deterministic architectural map of an indexed repository: stack and
freshness, module boundaries, entrypoints / routes / stores / jobs, high-fan-in
hubs, and test roots with detected runners. Ranking and truncation stay inside
a token budget (default 1200) using the same 4-character estimator as `cg pack`.
"""
from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from pathlib import Path

from .pack import MAX_BUDGET, MIN_BUDGET, estimate_tokens
from .query import CALL_LIKE

DEFAULT_BUDGET = 1200

_SKIP_TOP = frozenset({
    ".git", "node_modules", "vendor", "build", "dist", "target", "out",
    ".next", ".nuxt", ".dart_tool", "__pycache__", ".venv", "venv",
    ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea",
})
_TEST_DIRS = frozenset({
    "tests", "test", "spec", "specs", "__tests__", "testing", "testdata",
})
_SKIP_KINDS = frozenset({"module", "file", "package", "crate", "mod"})
_HUB_KINDS = frozenset({
    "function", "method", "class", "component", "composable", "store",
    "constructor", "struct", "type",
})
_ENTRY_KINDS = (
    "main", "cli_command", "management_command", "http_route", "ui_page",
    "queue_job", "scheduled", "listener", "websocket", "message_handler",
    "llm_tool", "admin_panel",
)
_FANIN_EDGES = tuple(dict.fromkeys(list(CALL_LIKE) + [
    "IMPORTS", "USES_TYPE", "REFERENCES_TYPE", "INSTANTIATES", "REFERENCES",
    "INJECTS",
]))
_ROLE_HINTS = (
    ("test", frozenset({"test"})),
    ("api", frozenset({"route", "http", "endpoint"})),
    ("ui", frozenset({"page", "component", "layout", "composable"})),
    ("data", frozenset({"table", "store", "column"})),
    ("jobs", frozenset({"job", "listener", "command"})),
)

# Default item caps; trimmed from the tail when the budget is tight.
_CAPS = {
    "modules": 12,
    "entrypoints": 8,
    "routes": 8,
    "pages": 6,
    "stores": 8,
    "jobs": 6,
    "hubs": 8,
    "hub_symbols": 6,
    "test_roots": 6,
    "runners": 6,
}
# Shrink later sections first so stack and modules survive a tight budget.
_SHRINK_ORDER = (
    "hub_symbols", "hubs", "runners", "test_roots", "pages", "jobs",
    "stores", "routes", "entrypoints", "modules",
)


def clamp_budget(budget) -> int:
    try:
        n = int(budget)
    except (TypeError, ValueError):
        n = DEFAULT_BUDGET
    if n <= 0:
        raise ValueError("budget must be a positive integer")
    return min(MAX_BUDGET, max(MIN_BUDGET, n))


def _norm(path: str | None) -> str:
    return (path or "").replace("\\", "/").lstrip("./")


def _top(path: str | None) -> str:
    rel = _norm(path)
    if not rel:
        return "."
    if "/" not in rel:
        return "."
    part = rel.split("/", 1)[0]
    return part or "."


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


def _role(kinds: Counter, top: str) -> str:
    if top in _TEST_DIRS or kinds.get("test", 0) > sum(kinds.values()) / 2:
        return "tests"
    best, score = "code", 0
    for role, group in _ROLE_HINTS:
        n = sum(kinds.get(k, 0) for k in group)
        if n > score:
            best, score = role, n
    if score == 0:
        return "code"
    return best


def _sha_short(sha) -> str | None:
    if isinstance(sha, dict):
        parts = []
        for name in sorted(sha):
            parts.append(f"{name}:{_sha_short(sha[name]) or '-'}")
        return ",".join(parts) or None
    if not sha:
        return None
    text = str(sha)
    return text[:12] if len(text) > 12 else text


def _project_roots(st, root: str | None) -> list[Path]:
    """Checkouts that belong to this graph: explicit root, indexed root, linked source graphs."""
    found: list[Path] = []
    seen: set[str] = set()

    def add(p):
        if not p:
            return
        path = Path(p)
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key in seen or not path.is_dir():
            return
        seen.add(key)
        found.append(path)

    add(root)
    meta = st.meta() or {}
    add(meta.get("root"))
    sources = meta.get("sources") or {}
    if isinstance(sources, dict):
        from .core.store import GraphStore
        for dbp in sources.values():
            if not dbp or not Path(str(dbp)).is_file():
                continue
            try:
                src = GraphStore(str(dbp))
                try:
                    add((src.meta() or {}).get("root"))
                finally:
                    src.db.close()
            except Exception:  # noqa: BLE001
                continue
    if not found and not meta.get("repos"):
        add(os.getcwd())
    return found


def _file_count(st) -> int:
    try:
        n = st.q("SELECT count(*) c FROM files")[0]["c"]
        if n:
            return int(n)
    except Exception:  # noqa: BLE001
        pass
    row = st.q("SELECT count(DISTINCT file) c FROM nodes WHERE file IS NOT NULL AND file != ''")
    return int(row[0]["c"] if row else 0)


def _symbol_count(st) -> int:
    q = ",".join("?" * len(_SKIP_KINDS))
    row = st.q(f"SELECT count(*) c FROM nodes WHERE kind NOT IN ({q})", tuple(_SKIP_KINDS))
    return int(row[0]["c"] if row else 0)


def _stack(st, root: str | None, db: str | None) -> dict:
    meta = st.meta() or {}
    stats = meta.get("stats") or {}
    detected = stats.get("detected") or {}
    presets = stats.get("presets") or {}
    languages = sorted((detected.get("languages") or presets.get("languages") or {}))
    if isinstance(presets.get("languages"), list) and not languages:
        languages = sorted(presets["languages"])
    frameworks = presets.get("frameworks") or detected.get("frameworks") or {}
    if isinstance(frameworks, dict):
        fw = sorted(frameworks)
    else:
        fw = sorted(str(x) for x in frameworks)
    applied = presets.get("applied") or presets.get("presets") or []
    if not languages:
        languages = sorted({r["lang"] for r in st.q(
            "SELECT DISTINCT lang FROM nodes WHERE lang IS NOT NULL AND lang != ''") if r["lang"]})
    fresh = {}
    if db:
        try:
            from .freshness import inspect
            fresh = inspect(db, root)
        except Exception:  # noqa: BLE001
            fresh = {}
    sha = fresh.get("git_head") or meta.get("git_head") or meta.get("commit") or ""
    sha_short = _sha_short(sha)
    return {
        "project": meta.get("project"),
        "languages": languages,
        "frameworks": fw,
        "presets": [p for p in applied if p != "common"],
        "files": _file_count(st),
        "symbols": _symbol_count(st),
        "git_head": sha or None,
        "git_head_short": sha_short,
        "git_ref": fresh.get("git_ref") or meta.get("git_ref"),
        "indexed_at": fresh.get("indexed_at") or meta.get("indexed_at"),
        "freshness": fresh.get("status") or "unknown",
        "dirty": bool(fresh.get("dirty")),
    }


def _modules(st) -> list[dict]:
    files_by: dict[str, set[str]] = defaultdict(set)
    kinds_by: dict[str, Counter] = defaultdict(Counter)
    symbols_by: dict[str, int] = defaultdict(int)
    for r in st.q("SELECT file, kind FROM nodes WHERE file IS NOT NULL AND file != ''"):
        top = _top(r["file"])
        if top in _SKIP_TOP:
            continue
        files_by[top].add(_norm(r["file"]))
        kinds_by[top][r["kind"]] += 1
        if r["kind"] not in _SKIP_KINDS:
            symbols_by[top] += 1
    rows = []
    for name in files_by:
        rows.append({
            "name": name,
            "role": _role(kinds_by[name], name),
            "files": len(files_by[name]),
            "symbols": symbols_by[name],
        })
    rows.sort(key=lambda r: (-r["symbols"], -r["files"], r["name"]))
    return rows


def _named_nodes(st, sql: str, params=()) -> list[dict]:
    out = []
    for r in st.q(sql, params):
        out.append({
            "name": r["name"],
            "kind": r["kind"],
            "file": _norm(r["file"]) or None,
            "line": r["line"],
            "entry_kind": r["entry_kind"],
        })
    return out


def _entrypoints(st) -> dict:
    counts = {r["entry_kind"]: r["c"] for r in st.q(
        "SELECT entry_kind, count(*) c FROM nodes "
        "WHERE entry_kind IS NOT NULL AND entry_kind != '' AND entry_kind != 'test' "
        "GROUP BY entry_kind")}
    samples = []
    for kind in _ENTRY_KINDS:
        if kind not in counts:
            continue
        rows = _named_nodes(
            st,
            "SELECT name, kind, file, line, entry_kind FROM nodes "
            "WHERE entry_kind=? ORDER BY name, file, line LIMIT 4",
            (kind,))
        samples.append({"kind": kind, "count": counts[kind], "items": rows})
    extra = sorted(k for k in counts if k not in _ENTRY_KINDS)
    for kind in extra:
        rows = _named_nodes(
            st,
            "SELECT name, kind, file, line, entry_kind FROM nodes "
            "WHERE entry_kind=? ORDER BY name, file, line LIMIT 4",
            (kind,))
        samples.append({"kind": kind, "count": counts[kind], "items": rows})
    routes = _named_nodes(
        st,
        "SELECT name, kind, file, line, entry_kind FROM nodes "
        "WHERE kind='route' ORDER BY name, file, line")
    pages = _named_nodes(
        st,
        "SELECT name, kind, file, line, entry_kind FROM nodes "
        "WHERE kind='page' ORDER BY name, file, line")
    stores = _named_nodes(
        st,
        "SELECT name, kind, file, line, entry_kind FROM nodes "
        "WHERE kind IN ('table', 'store') ORDER BY kind, name, file")
    jobs = _named_nodes(
        st,
        "SELECT name, kind, file, line, entry_kind FROM nodes "
        "WHERE kind IN ('job', 'command') OR entry_kind IN "
        "('queue_job', 'scheduled', 'cli_command', 'management_command') "
        "ORDER BY name, file, line")
    return {
        "counts": {k: counts[k] for k in sorted(counts)},
        "groups": samples,
        "routes": routes,
        "pages": pages,
        "stores": stores,
        "jobs": jobs,
    }


def _hubs(st) -> dict:
    fan_file: Counter = Counter()
    fan_sym: Counter = Counter()
    labels: dict[str, dict] = {}
    kinds_sql = ",".join("?" * len(_FANIN_EDGES))
    rows = st.q(
        f"SELECT e.src, e.dst, src.file AS src_file, dst.file AS dst_file, "
        f"dst.kind AS dst_kind, dst.name AS dst_name "
        f"FROM edges e "
        f"JOIN nodes src ON src.id = e.src "
        f"JOIN nodes dst ON dst.id = e.dst "
        f"WHERE e.kind IN ({kinds_sql})",
        _FANIN_EDGES)
    for r in rows:
        src_f, dst_f = _norm(r["src_file"]), _norm(r["dst_file"])
        if not dst_f or src_f == dst_f:
            continue
        if _is_test_path(dst_f) or _is_test_path(src_f):
            continue
        if r["dst_kind"] in _SKIP_KINDS:
            continue
        fan_file[dst_f] += 1
        if r["dst_kind"] in _HUB_KINDS:
            fan_sym[r["dst"]] += 1
            labels[r["dst"]] = {
                "id": r["dst"], "name": r["dst_name"], "kind": r["dst_kind"],
                "file": dst_f,
            }
    files = [{"file": f, "fan_in": n} for f, n in
             sorted(fan_file.items(), key=lambda kv: (-kv[1], kv[0]))]
    symbols = []
    for nid, n in sorted(fan_sym.items(), key=lambda kv: (-kv[1], kv[0])):
        row = dict(labels[nid])
        row["fan_in"] = n
        symbols.append(row)
    return {"files": files, "symbols": symbols}


def _test_roots_and_runners(st, roots: list[Path]) -> dict:
    files: set[str] = set()
    for r in st.q("SELECT DISTINCT file FROM nodes WHERE file IS NOT NULL AND "
                  "(kind='test' OR entry_kind='test')"):
        if r["file"]:
            files.add(_norm(r["file"]))
    try:
        for r in st.q("SELECT path FROM files"):
            if _is_test_path(r["path"]):
                files.add(_norm(r["path"]))
    except Exception:  # noqa: BLE001
        pass
    test_dirs: Counter = Counter()
    for f in files:
        top = _top(f)
        if top in _TEST_DIRS or _is_test_path(f):
            test_dirs[top if top in _TEST_DIRS or "/" in f else str(Path(f).parent) or "."] += 1
        else:
            test_dirs[top] += 1
    # Prefer directory roots; collapse file-at-root tests under '.'
    root_rows = [{"path": p, "files": n} for p, n in
                 sorted(test_dirs.items(), key=lambda kv: (-kv[1], kv[0]))]
    runners = _detect_runners_many(roots, files)
    return {"roots": root_rows, "runners": runners, "test_files": len(files)}


def _detect_runners_many(roots: list[Path], test_files: set[str]) -> list[dict]:
    seen = set()
    out = []
    for root in roots:
        for row in _detect_runners(root, test_files):
            key = (row["ecosystem"], row["runner"])
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
    return out


def _detect_runners(root: Path | None, test_files: set[str]) -> list[dict]:
    """Project-level runners, reusing tests_for detection. Stable ecosystem order."""
    from .tests_for import (
        detect_dart_runner, detect_js_runner, detect_php_runner, detect_swift_runner,
    )
    if root is None or not root.is_dir():
        return []
    exts = {Path(f).suffix.lower() for f in test_files}
    out: list[dict] = []

    def add(ecosystem, runner, command):
        out.append({"ecosystem": ecosystem, "runner": runner, "command": command})

    py = any(exts & {".py"}) or (root / "pyproject.toml").is_file() or (root / "pytest.ini").is_file() \
        or (root / "setup.cfg").is_file()
    if py and (any(Path(f).suffix == ".py" for f in test_files) or (root / "tests").is_dir()
               or (root / "pytest.ini").is_file()
               or "pytest" in _read_text(root / "pyproject.toml").lower()):
        add("python", "pytest", "pytest")
    js = detect_js_runner(root)
    if js or any(exts & {".ts", ".tsx", ".js", ".jsx", ".mts", ".cts"}):
        runner = js or "vitest"
        cmd = "jest" if runner == "jest" else "vitest run"
        if js or any(_is_test_path(f) and Path(f).suffix.lower() in
                     {".ts", ".tsx", ".js", ".jsx"} for f in test_files):
            add("javascript", runner, cmd)
    if (root / "go.mod").is_file() or any(f.endswith("_test.go") or f.endswith(".go") and _is_test_path(f)
                                          for f in test_files):
        if (root / "go.mod").is_file() or any(f.endswith(".go") for f in test_files):
            add("go", "go test", "go test ./...")
    if (root / "Cargo.toml").is_file():
        add("rust", "cargo test", "cargo test")
    php_markers = (root / "phpunit.xml").is_file() or (root / "phpunit.xml.dist").is_file() \
        or (root / "artisan").is_file() or (root / "composer.json").is_file()
    if php_markers and (any(f.endswith(".php") for f in test_files) or (root / "artisan").is_file()
                        or (root / "phpunit.xml").is_file() or (root / "phpunit.xml.dist").is_file()):
        kind = detect_php_runner(root)
        if kind == "artisan":
            add("php", "artisan", "php artisan test")
        else:
            add("php", "phpunit", "phpunit")
    if (root / "pom.xml").is_file() or (root / "build.gradle").is_file() or (root / "build.gradle.kts").is_file() \
            or (root / "gradlew").is_file():
        gradle = "./gradlew test" if (root / "gradlew").is_file() else (
            "mvn test" if (root / "pom.xml").is_file() else "gradle test")
        runner = "maven" if gradle.startswith("mvn") else "gradle"
        add("jvm", runner, gradle)
    if (root / "Package.swift").is_file() or any(root.glob("*.xcodeproj")) or any(root.glob("*.xcworkspace")):
        kind = detect_swift_runner(root)
        add("swift", kind, "xcodebuild test" if kind == "xcodebuild" else "swift test")
    if (root / "pubspec.yaml").is_file():
        kind = detect_dart_runner(root)
        add("dart", kind, "flutter test" if kind == "flutter" else "dart test")
    return out


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def collect(st, *, root: str | None = None, db: str | None = None) -> dict:
    """Full orientation payload before budget trimming. Deterministic."""
    meta = st.meta() or {}
    roots = _project_roots(st, root)
    root = str(roots[0]) if roots else (root or meta.get("root"))
    db = db or getattr(st, "path", None)
    return {
        "stack": _stack(st, root, db),
        "modules": _modules(st),
        "surface": _entrypoints(st),
        "hubs": _hubs(st),
        "tests": _test_roots_and_runners(st, roots),
    }


def _slice(data: dict, caps: dict) -> dict:
    surface = data["surface"]
    tests = data["tests"]
    hubs = data["hubs"]
    groups = []
    for g in surface["groups"][: caps["entrypoints"]]:
        groups.append({**g, "items": g["items"][:3]})
    return {
        "stack": data["stack"],
        "modules": data["modules"][: caps["modules"]],
        "surface": {
            "counts": surface["counts"],
            "groups": groups,
            "routes": surface["routes"][: caps["routes"]],
            "pages": surface["pages"][: caps["pages"]],
            "stores": surface["stores"][: caps["stores"]],
            "jobs": surface["jobs"][: caps["jobs"]],
            "route_total": len(surface["routes"]),
            "page_total": len(surface["pages"]),
            "store_total": len(surface["stores"]),
            "job_total": len(surface["jobs"]),
        },
        "hubs": {
            "files": hubs["files"][: caps["hubs"]],
            "symbols": hubs["symbols"][: caps["hub_symbols"]],
            "file_total": len(hubs["files"]),
            "symbol_total": len(hubs["symbols"]),
        },
        "tests": {
            "roots": tests["roots"][: caps["test_roots"]],
            "runners": tests["runners"][: caps["runners"]],
            "test_files": tests["test_files"],
            "root_total": len(tests["roots"]),
            "runner_total": len(tests["runners"]),
        },
    }


def _loc(item: dict) -> str:
    f, line = item.get("file"), item.get("line")
    if f and line:
        return f"{f}:{line}"
    return f or ""


def render(view: dict, *, budget: int, omitted: dict, truncated: bool) -> str:
    st = view["stack"]
    langs = ",".join(st.get("languages") or []) or "-"
    fws = ",".join(st.get("frameworks") or []) or "-"
    sha = st.get("git_head_short") or "-"
    lines = [
        "# onboard",
        (f"stack: {langs}  frameworks: {fws}  files={st.get('files', 0)}  "
         f"symbols={st.get('symbols', 0)}  sha={sha}  freshness={st.get('freshness') or 'unknown'}"),
    ]
    if st.get("presets"):
        lines.append("presets: " + ",".join(st["presets"]))
    lines.append("## modules")
    if view["modules"]:
        for m in view["modules"]:
            label = m["name"] if m["name"] == "." else f"{m['name']}/"
            lines.append(f"{label}  {m['role']}  files={m['files']}  symbols={m['symbols']}")
    else:
        lines.append("(none)")
    surf = view["surface"]
    lines.append("## surface")
    if surf["counts"]:
        lines.append("entrypoints: " + "  ".join(f"{k}={surf['counts'][k]}" for k in surf["counts"]))
    else:
        lines.append("entrypoints: (none)")
    for g in surf["groups"]:
        names = ", ".join(i["name"] for i in g["items"] if i.get("name"))
        extra = f"  {names}" if names else ""
        lines.append(f"{g['kind']} ×{g['count']}{extra}")
    if surf["routes"]:
        lines.append("routes: " + "; ".join(
            f"{r['name']}" + (f" @{_loc(r)}" if _loc(r) else "") for r in surf["routes"]))
        if surf["route_total"] > len(surf["routes"]):
            lines.append(f"routes: +{surf['route_total'] - len(surf['routes'])} more")
    if surf["pages"]:
        lines.append("pages: " + "; ".join(p["name"] for p in surf["pages"]))
        if surf["page_total"] > len(surf["pages"]):
            lines.append(f"pages: +{surf['page_total'] - len(surf['pages'])} more")
    if surf["stores"]:
        lines.append("stores: " + "; ".join(f"{s['kind']}:{s['name']}" for s in surf["stores"]))
        if surf["store_total"] > len(surf["stores"]):
            lines.append(f"stores: +{surf['store_total'] - len(surf['stores'])} more")
    if surf["jobs"]:
        lines.append("jobs: " + "; ".join(
            f"{j['name']}" + (f" @{_loc(j)}" if _loc(j) else "") for j in surf["jobs"]))
        if surf["job_total"] > len(surf["jobs"]):
            lines.append(f"jobs: +{surf['job_total'] - len(surf['jobs'])} more")
    hubs = view["hubs"]
    lines.append("## hubs")
    if hubs["files"]:
        for h in hubs["files"]:
            lines.append(f"{h['file']}  fan_in={h['fan_in']}")
    else:
        lines.append("(none)")
    if hubs["symbols"]:
        lines.append("primitives: " + "; ".join(
            f"{s['name']} ({s['file']}, fan_in={s['fan_in']})" for s in hubs["symbols"]))
    tests = view["tests"]
    lines.append("## tests")
    lines.append(f"test_files: {tests['test_files']}")
    if tests["roots"]:
        lines.append("roots: " + ", ".join(f"{r['path']} ({r['files']})" for r in tests["roots"]))
    if tests["runners"]:
        lines.append("runners: " + ", ".join(
            f"{r['runner']} (`{r['command']}`)" for r in tests["runners"]))
    elif tests["test_files"]:
        lines.append("runners: (none detected)")
    body = "\n".join(lines)
    used = 0
    text = body
    for _ in range(4):
        footer = _footer(used, budget, omitted, truncated)
        text = body + "\n" + footer
        nxt = estimate_tokens(text)
        if nxt == used:
            break
        used = nxt
    return text


def _footer(used: int, budget: int, omitted: dict, truncated: bool) -> str:
    bits = [f"budget: {used}/{budget} tokens"]
    if truncated:
        bits.append("truncated")
    kept = {k: v for k, v in omitted.items() if v}
    if kept:
        bits.append("omitted: " + " ".join(f"{k}={kept[k]}" for k in sorted(kept)))
    return "  ".join(bits)


def _omitted(data: dict, view: dict) -> dict:
    surf, vs = data["surface"], view["surface"]
    return {
        "modules": max(0, len(data["modules"]) - len(view["modules"])),
        "entrypoints": max(0, len(surf["groups"]) - len(vs["groups"])),
        "routes": max(0, len(surf["routes"]) - len(vs["routes"])),
        "pages": max(0, len(surf["pages"]) - len(vs["pages"])),
        "stores": max(0, len(surf["stores"]) - len(vs["stores"])),
        "jobs": max(0, len(surf["jobs"]) - len(vs["jobs"])),
        "hubs": max(0, len(data["hubs"]["files"]) - len(view["hubs"]["files"])),
        "hub_symbols": max(0, len(data["hubs"]["symbols"]) - len(view["hubs"]["symbols"])),
        "test_roots": max(0, len(data["tests"]["roots"]) - len(view["tests"]["roots"])),
        "runners": max(0, len(data["tests"]["runners"]) - len(view["tests"]["runners"])),
    }


def _totals(data: dict) -> dict:
    return {
        "modules": len(data["modules"]),
        "entrypoints": len(data["surface"]["groups"]),
        "routes": len(data["surface"]["routes"]),
        "pages": len(data["surface"]["pages"]),
        "stores": len(data["surface"]["stores"]),
        "jobs": len(data["surface"]["jobs"]),
        "hubs": len(data["hubs"]["files"]),
        "hub_symbols": len(data["hubs"]["symbols"]),
        "test_roots": len(data["tests"]["roots"]),
        "runners": len(data["tests"]["runners"]),
    }


def _payload(view: dict, data: dict, *, budget: int, markdown: str, omitted: dict,
             truncated: bool, tokens_used: int) -> dict:
    return {
        "budget": budget,
        "tokens_used": tokens_used,
        "truncated": truncated,
        "omitted": {k: v for k, v in omitted.items() if v},
        "stack": view["stack"],
        "modules": view["modules"],
        "surface": view["surface"],
        "hubs": view["hubs"],
        "tests": view["tests"],
    }


def to_json(res: dict) -> str:
    payload = {k: v for k, v in res.items() if k not in ("markdown", "json", "format")}
    return json.dumps(payload, default=str, sort_keys=True, separators=(",", ":"))


def format_result(res: dict, fmt: str = "markdown") -> str:
    if (fmt or "markdown") == "json":
        return res.get("json") or to_json(res)
    return res.get("markdown") or ""


def _fit_text(data: dict, budget: int, fmt: str) -> tuple[dict, str, dict, bool]:
    caps = dict(_CAPS)
    totals = _totals(data)
    truncated = False
    view = _slice(data, caps)
    omitted = _omitted(data, view)
    markdown = render(view, budget=budget, omitted=omitted, truncated=False)
    payload = _payload(view, data, budget=budget, markdown=markdown, omitted=omitted,
                       truncated=False, tokens_used=estimate_tokens(markdown))
    if fmt == "json":
        payload["tokens_used"] = estimate_tokens(to_json(payload))
        payload["tokens_used"] = estimate_tokens(to_json(payload))
    text = to_json(payload) if fmt == "json" else markdown

    def over(s: str) -> bool:
        return estimate_tokens(s) > budget

    guard = 0
    floor = 2
    while over(text) and guard < 400:
        guard += 1
        shrunk = False
        for key in _SHRINK_ORDER:
            if caps[key] > floor:
                caps[key] -= 1
                shrunk = True
                break
        if not shrunk:
            if floor > 0:
                floor -= 1
                continue
            break
        truncated = True
        view = _slice(data, caps)
        omitted = _omitted(data, view)
        markdown = render(view, budget=budget, omitted=omitted, truncated=True)
        payload = _payload(view, data, budget=budget, markdown=markdown, omitted=omitted,
                           truncated=True, tokens_used=estimate_tokens(markdown))
        if fmt == "json":
            payload["tokens_used"] = estimate_tokens(to_json(payload))
            payload["tokens_used"] = estimate_tokens(to_json(payload))
        text = to_json(payload) if fmt == "json" else markdown

    # Last resort: stack + a few modules, still inside the cap.
    if over(text):
        truncated = True
        caps = {k: 0 for k in _CAPS}
        caps["modules"] = min(3, totals["modules"])
        view = _slice(data, caps)
        omitted = _omitted(data, view)
        markdown = render(view, budget=budget, omitted=omitted, truncated=True)
        payload = _payload(view, data, budget=budget, markdown=markdown, omitted=omitted,
                           truncated=True, tokens_used=estimate_tokens(markdown))
        if fmt == "json":
            payload["tokens_used"] = estimate_tokens(to_json(payload))
            payload["tokens_used"] = estimate_tokens(to_json(payload))
        text = to_json(payload) if fmt == "json" else markdown
    if over(text) and fmt == "json":
        truncated = True
        stack = data["stack"]
        minimal = {
            "budget": budget,
            "tokens_used": 0,
            "truncated": True,
            "stack": {
                "languages": stack.get("languages") or [],
                "files": stack.get("files"),
                "symbols": stack.get("symbols"),
                "git_head_short": stack.get("git_head_short"),
                "freshness": stack.get("freshness"),
            },
        }
        text = json.dumps(minimal, default=str, sort_keys=True, separators=(",", ":"))
        minimal["tokens_used"] = estimate_tokens(text)
        text = json.dumps(minimal, default=str, sort_keys=True, separators=(",", ":"))
        if estimate_tokens(text) > budget:
            tiny = {"budget": budget, "truncated": True, "tokens_used": 0}
            text = json.dumps(tiny, sort_keys=True, separators=(",", ":"))
            tiny["tokens_used"] = estimate_tokens(text)
            text = json.dumps(tiny, sort_keys=True, separators=(",", ":"))
        payload = {**payload, **minimal, "truncated": True, "markdown": markdown}
        payload["tokens_used"] = estimate_tokens(text)
        payload["json"] = text
        return payload, text, omitted, truncated
    if over(text):
        # Hard clip markdown: keep a deterministic prefix that fits, including a budget line.
        truncated = True
        clip = max(0, budget * 4 - 32)
        stub = (markdown[:clip].rstrip() + "\n") if clip else ""
        footer = _footer(0, budget, omitted, True)
        text = stub + footer
        used = estimate_tokens(text)
        footer = _footer(used, budget, omitted, True)
        text = stub + footer
        if estimate_tokens(text) > budget:
            text = footer
        markdown = text
        payload["truncated"] = True
        payload["markdown"] = markdown
        payload["tokens_used"] = estimate_tokens(markdown)

    # Settle tokens_used against the final rendered form.
    if fmt == "json":
        payload["tokens_used"] = estimate_tokens(to_json(payload))
        payload["tokens_used"] = estimate_tokens(to_json(payload))
        text = to_json(payload)
        if estimate_tokens(text) > budget:
            tiny = {"budget": budget, "truncated": True, "tokens_used": 0,
                    "stack": {"languages": (data["stack"].get("languages") or [])[:4],
                              "freshness": data["stack"].get("freshness")}}
            text = json.dumps(tiny, default=str, sort_keys=True, separators=(",", ":"))
            tiny["tokens_used"] = estimate_tokens(text)
            text = json.dumps(tiny, default=str, sort_keys=True, separators=(",", ":"))
            payload.update(tiny)
    else:
        markdown = text
        payload["markdown"] = markdown
        payload["tokens_used"] = estimate_tokens(markdown)
        payload["json"] = to_json(payload)
        return payload, markdown, omitted, truncated

    payload["json"] = text
    payload["markdown"] = markdown
    return payload, text, omitted, truncated


def onboard(st, *, budget=DEFAULT_BUDGET, root: str | None = None, db: str | None = None,
            fmt: str = "markdown") -> dict:
    """Build a compact orientation. `fmt` is markdown or json; both stay inside `budget`."""
    budget = clamp_budget(budget)
    fmt = "json" if fmt == "json" else "markdown"
    data = collect(st, root=root, db=db or getattr(st, "path", None))
    payload, _text, omitted, truncated = _fit_text(data, budget, fmt)
    payload["omitted"] = {k: v for k, v in omitted.items() if v}
    payload["truncated"] = truncated or bool(payload.get("truncated"))
    payload["format"] = fmt
    return payload
