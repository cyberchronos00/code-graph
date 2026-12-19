"""`cg brief`: a budgeted starting-scope pack for a task or issue.

Given free-text plus optional file / symbol seeds, rank starting points, then
pack connections, reusable helpers, related tests and tight snippets into a
line budget so a developer or agent can start editing without a hunt of
separate queries.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
from pathlib import Path

from . import query as Q
from .core.store import GraphStore

DEFAULT_MAX_LINES = 200
MIN_MAX_LINES = 20
MAX_MAX_LINES = 2000
START_LIMIT = 8
CONN_LIMIT = 24
REUSE_LIMIT = 6
TEST_LIMIT = 8
SNIPPET_SYMBOLS = 3
SNIPPET_LINES = 24

_SKIP_KINDS = frozenset({"module", "file", "field"})
_TEST_FILE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec)/|(?:^|/)test_[^/]*\.py$|_tests?\.py$|(?:^|/)conftest\.py$|"
    r"\.(?:test|spec)\.[cm]?[jt]sx?$")
_CALL_OUT = (
    "CALLS", "INSTANTIATES", "DISPATCHES", "HTTP_CALLS", "ROUTES_TO", "HANDLED_BY",
    "READS_TABLE", "WRITES_TABLE", "READS_COLUMN", "WRITES_COLUMN",
    "READS_SETTING", "WRITES_SETTING", "READS_CONFIG", "USES_STORE", "USES_COMPOSABLE",
    "MATCHES_ROUTE", "RENDERS",
)
_SETTING_EDGES = ("READS_SETTING", "WRITES_SETTING")
_EVENT_KINDS = frozenset({"job", "listener", "event", "channel", "schedule"})


def _as_list(value) -> list[str]:
    if value is None or value is False:
        return []
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    out = []
    for item in value:
        out.extend(_as_list(item) if not isinstance(item, str) else ([item.strip()] if item.strip() else []))
    return out


def _clamp_lines(n: int) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = DEFAULT_MAX_LINES
    return min(MAX_MAX_LINES, max(MIN_MAX_LINES, n))


def _loc(node) -> str:
    if not node:
        return "?"
    f, line = node["file"] if not isinstance(node, dict) else node.get("file"), \
        node["line"] if not isinstance(node, dict) else node.get("line")
    if f and line:
        return f"{f}:{line}"
    return f or "?"


def _row(st: GraphStore, nid: str) -> dict | None:
    n = st.node(nid)
    if not n:
        return None
    return {"id": n["id"], "kind": n["kind"], "name": n["name"], "fqn": n["fqn"],
            "file": n["file"], "line": n["line"], "end_line": n["end_line"],
            "entry_kind": n["entry_kind"]}


def _is_test(row: dict | None) -> bool:
    if not row:
        return False
    if row.get("kind") == "test" or row.get("entry_kind") == "test":
        return True
    return bool(_TEST_FILE.search((row.get("file") or "").replace("\\", "/")))


def _file_hit(path: str | None, patterns: list[str]) -> bool:
    if not path or not patterns:
        return False
    p = path.replace("\\", "/")
    base = os.path.basename(p)
    for pat in patterns:
        g = pat.replace("\\", "/").lstrip("./")
        if p == g or p.endswith("/" + g) or fnmatch.fnmatch(p, g) or fnmatch.fnmatch(p, "*/" + g) \
                or fnmatch.fnmatch(base, g):
            return True
    return False


def _seed_ids(st: GraphStore, files: list[str], symbols: list[str]) -> list[tuple[str, str]]:
    """(id, reason) for explicit file / symbol seeds, files first."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(nid: str, reason: str) -> None:
        if nid and nid not in seen:
            seen.add(nid)
            found.append((nid, reason))

    if files:
        for pat in files:
            ids = Q.file_symbols(st, pat)
            if not ids:
                for row in st.q("SELECT id, file, kind FROM nodes WHERE file IS NOT NULL AND kind NOT IN ('module', 'file')"):
                    if _file_hit(row["file"], [pat]):
                        ids.append(row["id"])
            for nid in ids:
                add(nid, f"seed file {pat}")
    for spec in symbols:
        ids = list(dict.fromkeys(Q.resolve_targets(st, spec)))
        if not ids:
            ids = [n["id"] for n in Q.search(st, spec, limit=8)["nodes"]]
        for nid in ids:
            add(nid, f"seed symbol {spec}")
    return found


def _concept_hits(st: GraphStore, task: str) -> list[dict]:
    from . import concepts as C
    from .reuse import tokens
    hits = []
    seen = set()
    for tok in tokens(task)[:10]:
        try:
            res = C.resolutions(st, tok, client=False)
        except Exception:  # noqa: BLE001 — a missing resolution table is not a brief failure
            continue
        sites = list(res.get("backend_sites") or []) + list(res.get("client") or [])
        if not sites:
            continue
        key = res.get("concept") or tok
        if key in seen:
            continue
        seen.add(key)
        site = sites[0]
        hits.append({
            "id": site.get("id") or f"concept:{key}",
            "kind": "concept",
            "name": key,
            "file": site.get("file"),
            "line": site.get("line"),
            "reason": f"concept {key} ({len(sites)} resolution site{'s' if len(sites) != 1 else ''})",
            "score": 40,
        })
    return hits


def _starting_points(st: GraphStore, task: str, files: list[str], symbols: list[str]) -> list[dict]:
    from . import explore as EX
    ranked: dict[str, dict] = {}

    def consider(nid: str, score: int, reason: str, *, allow_test: bool = False) -> None:
        row = _row(st, nid)
        if not row or row["kind"] in _SKIP_KINDS:
            return
        if _is_test(row) and not allow_test:
            return
        prev = ranked.get(nid)
        if prev is None or score > prev["score"]:
            ranked[nid] = {**row, "score": score, "reason": reason}

    for nid, reason in _seed_ids(st, files, symbols):
        consider(nid, 200, reason, allow_test=True)

    if task.strip():
        symbols_found, stems = EX.resolve(st, task, START_LIMIT)
        for i, sym in enumerate(symbols_found):
            consider(sym["id"], 120 - i, f"task match (score {sym.get('score', 0)})")
        if len(ranked) < START_LIMIT:
            for stem in stems:
                for node in Q.search(st, stem, limit=20)["nodes"]:
                    consider(node["id"], 50, f"name contains {stem!r}")
                    if len(ranked) >= START_LIMIT:
                        break
        for hit in _concept_hits(st, task):
            nid = hit["id"]
            if st.node(nid):
                consider(nid, hit["score"], hit["reason"])
            else:
                ranked[nid] = hit

    out = sorted(ranked.values(), key=lambda r: (-r["score"], r.get("file") or "", r.get("line") or 0, r["id"]))
    return out


def _immediate_callees(st: GraphStore, nid: str) -> list[dict]:
    rows = []
    for e in st.q(
        f"SELECT dst, kind, file, line, confidence FROM edges WHERE src=? AND kind IN ({','.join('?' * len(_CALL_OUT))}) "
        "ORDER BY line, dst",
        (nid, *_CALL_OUT),
    ):
        dst = _row(st, e["dst"]) or {"id": e["dst"], "kind": e["dst"].split(":", 1)[0], "name": Q.short_id(e["dst"]),
                                     "file": e["file"], "line": e["line"]}
        rows.append({"id": e["dst"], "kind": dst.get("kind"), "name": Q.short_id(e["dst"]),
                     "edge": e["kind"], "at": f"{e['file']}:{e['line']}" if e["file"] else None,
                     "confidence": e["confidence"], "repo": _repo_of(st, e["dst"])})
    return rows


def _repo_of(st: GraphStore, nid: str) -> str | None:
    n = st.node(nid)
    if not n:
        return None
    try:
        attrs = json.loads(n["attrs"] or "{}")
    except (TypeError, json.JSONDecodeError):
        attrs = {}
    if attrs.get("repo"):
        return attrs["repo"]
    f = n["file"] or ""
    repos = (st.meta() or {}).get("repos") or []
    for name in repos:
        if f == name or f.startswith(name + "/"):
            return name
    return None


def _connections(st: GraphStore, starts: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple] = set()

    def add(item: dict) -> None:
        key = (item.get("role"), item.get("from"), item.get("id"), item.get("edge"))
        if key in seen:
            return
        seen.add(key)
        out.append(item)

    for start in starts:
        sid = start["id"]
        if start.get("kind") == "concept" and not st.node(sid):
            continue
        try:
            imp = Q.impact(st, sid)
        except Exception:  # noqa: BLE001
            imp = {"callers": [], "entry_points": []}
        for c in (imp.get("callers") or [])[:6]:
            if c.get("depth", 1) != 1:
                continue
            add({"role": "caller", "from": sid, "id": c["id"], "kind": c.get("kind"),
                 "name": Q.short_id(c["id"]), "file": c.get("file"), "line": c.get("line"),
                 "depth": c.get("depth"), "repo": _repo_of(st, c["id"])})
        for ep in (imp.get("entry_points") or [])[:4]:
            add({"role": "entry", "from": sid, "id": ep.get("id") or ep.get("name"),
                 "kind": ep.get("entry_kind") or ep.get("kind"), "name": ep.get("name"),
                 "file": ep.get("file"), "line": ep.get("line"), "repo": _repo_of(st, ep.get("id") or "")})
        for cal in _immediate_callees(st, sid)[:8]:
            role = "callee"
            kind = cal.get("kind")
            edge = cal.get("edge") or ""
            if kind in ("table", "column") or edge.endswith("_TABLE") or edge.endswith("_COLUMN"):
                role = "table"
            elif kind in ("setting",) or edge in _SETTING_EDGES:
                role = "setting"
            elif kind in ("config", "env"):
                role = "setting"
            elif kind in _EVENT_KINDS or edge in ("DISPATCHES", "LISTENED_BY", "SCHEDULES"):
                role = "event"
            elif kind in ("route", "http") or edge in ("HTTP_CALLS", "MATCHES_ROUTE", "ROUTES_TO"):
                role = "route"
            add({"role": role, "from": sid, **cal})
        try:
            ds = Q.downstream(st, sid)
        except Exception:  # noqa: BLE001
            ds = {"sinks": {}}
        sinks = ds.get("sinks") or {}
        for kind, role in (("table", "table"), ("column", "table"), ("route", "route"), ("http", "route"),
                           ("job", "event"), ("config", "setting"), ("env", "setting")):
            for item in (sinks.get(kind) or [])[:4]:
                add({"role": role, "from": sid, "id": item["id"], "kind": item.get("kind") or kind,
                     "name": item.get("name") or Q.short_id(item["id"]), "file": item.get("file"),
                     "line": item.get("line"), "edge": ((item.get("path") or [{}])[-1] or {}).get("kind"),
                     "repo": _repo_of(st, item["id"])})
        for e in st.q("SELECT dst, kind, file, line FROM edges WHERE src=? AND kind IN ('READS_SETTING', 'WRITES_SETTING')",
                      (sid,)):
            add({"role": "setting", "from": sid, "id": e["dst"], "kind": "setting",
                 "name": Q.short_id(e["dst"]), "edge": e["kind"],
                 "at": f"{e['file']}:{e['line']}" if e["file"] else None, "repo": _repo_of(st, e["dst"])})
        # cross-repo: a MATCHES_ROUTE hop is the linked-graph signal
        for e in st.q("SELECT src, dst, kind, file, line FROM edges WHERE (src=? OR dst=?) AND kind='MATCHES_ROUTE'",
                      (sid, sid)):
            other = e["dst"] if e["src"] == sid else e["src"]
            add({"role": "cross_repo", "from": sid, "id": other, "kind": other.split(":", 1)[0],
                 "name": Q.short_id(other), "edge": "MATCHES_ROUTE",
                 "at": f"{e['file']}:{e['line']}" if e["file"] else None,
                 "repo": _repo_of(st, other)})
    return out


def _must_reuse(st: GraphStore, task: str, starts: list[dict], root: str | None,
                skip_ids: set[str] | None = None, connections: list[dict] | None = None) -> list[dict]:
    from . import reuse as R
    text = task.strip() or " ".join(Q.short_id(s["id"]) for s in starts[:3])
    if not text and not starts:
        return []
    found: list[dict] = []
    try:
        if text:
            found.extend((R.reuse(st, text, limit=REUSE_LIMIT + len(starts), root=root).get("results") or []))
        names = " ".join(Q.short_id(s["id"]) for s in starts[:3])
        if names and names != text:
            found.extend((R.reuse(st, names, limit=REUSE_LIMIT + len(starts), root=root).get("results") or []))
        if starts:
            found.extend((R.similar(st, starts[0]["id"], limit=REUSE_LIMIT, root=root).get("results") or []))
    except Exception:  # noqa: BLE001
        found = found or []
    start_ids = {s["id"] for s in starts} | set(skip_ids or ())
    rows, seen = [], set()

    def take(item: dict, why: list[str] | None = None) -> None:
        nid = item.get("id")
        if not nid or nid in start_ids or nid in seen or _is_test(item):
            return
        if item.get("kind") in _SKIP_KINDS or item.get("kind") == "test":
            return
        seen.add(nid)
        rows.append({"id": nid, "name": item.get("name") or Q.short_id(nid), "kind": item.get("kind"),
                     "file": item.get("file"), "line": item.get("line"),
                     "why": why if why is not None else (item.get("why") or []),
                     "score": item.get("score"), "doc": item.get("doc") or ""})

    for r in found:
        take(r)
        if len(rows) >= REUSE_LIMIT:
            return rows
    for c in connections or []:
        if c.get("role") != "callee" or c.get("kind") not in ("function", "method", "class", "component", "composable"):
            continue
        row = _row(st, c["id"])
        if row:
            take(row, [f"already called by {Q.short_id(c.get('from') or '')}"])
        if len(rows) >= REUSE_LIMIT:
            return rows
    areas = {(s.get("file") or "").replace("\\", "/").rsplit("/", 1)[0] for s in starts if s.get("file")}
    if areas:
        for raw in st.q("SELECT id, kind, name, file, line FROM nodes WHERE kind IN "
                        "('function', 'method', 'class', 'component', 'composable')"):
            row = dict(raw)
            parent = (row.get("file") or "").replace("\\", "/").rsplit("/", 1)[0]
            if parent in areas:
                take(row, [f"same area as {starts[0].get('file')}"])
            if len(rows) >= REUSE_LIMIT:
                break
    return rows


def _related_tests(st: GraphStore, starts: list[dict], files: list[str], root: str | None) -> list[dict]:
    ids = [s["id"] for s in starts if s.get("kind") != "concept" and st.node(s["id"])]
    tests: dict[str, dict] = {}
    if ids:
        try:
            cov = Q.tests_covering(st, "", targets=ids)
        except Exception:  # noqa: BLE001
            cov = {}
        for key in ("direct", "transitive", "ui"):
            for t in cov.get(key) or []:
                tid = t.get("test")
                if not tid or tid in tests:
                    continue
                tests[tid] = {"id": tid, "name": t.get("name") or Q.short_id(tid), "file": t.get("file"),
                              "line": t.get("line"), "via": key, "framework": t.get("framework")}
    if files:
        from .affected import affected, file_changes
        try:
            changes = file_changes(files, root or (st.meta() or {}).get("root") or os.getcwd())
            aff = affected(st, changes)
        except Exception:  # noqa: BLE001
            aff = {}
        bag = aff.get("tests") or {}
        groups = bag.values() if isinstance(bag, dict) else [bag]
        for group in groups:
            if not isinstance(group, list):
                continue
            for t in group:
                if not isinstance(t, dict):
                    continue
                tid = t.get("test") or t.get("id")
                if not tid or tid in tests:
                    continue
                tests[tid] = {"id": tid, "name": t.get("name") or Q.short_id(tid), "file": t.get("file"),
                              "line": t.get("line"), "via": t.get("via") or "affected",
                              "framework": t.get("framework")}
    rows = sorted(tests.values(), key=lambda t: (t.get("file") or "", t.get("line") or 0, t["id"]))
    return rows


def _read_lines(path: str, start: int, end: int, max_lines: int) -> dict | None:
    try:
        src = open(path, encoding="utf-8", errors="replace").read().split("\n")
    except OSError:
        return None
    lo, hi = max(1, start), min(len(src), end)
    body = [[i, src[i - 1]] for i in range(lo, hi + 1)]
    truncated = 0
    if len(body) > max_lines:
        truncated, body = len(body) - max_lines, body[:max_lines]
    return {"status": "ok", "file": path, "start": start, "end": end, "lines": body, "truncated": truncated}


def _linked_source(st: GraphStore, file: str, root: str | None) -> str | None:
    candidates = []
    if os.path.isabs(file) and os.path.isfile(file):
        return file
    if root:
        candidates.append(os.path.join(root, file))
        if "/" in file:
            candidates.append(os.path.join(root, file.split("/", 1)[1]))
    meta = st.meta() or {}
    mroot = meta.get("root")
    if mroot:
        candidates.append(os.path.join(str(mroot), file))
        if "/" in file:
            candidates.append(os.path.join(str(mroot), file.split("/", 1)[1]))
    sources = meta.get("sources") or {}
    if "/" in file:
        repo, rest = file.split("/", 1)
        dbp = sources.get(repo)
        if dbp and os.path.isfile(str(dbp)):
            try:
                member = GraphStore(dbp)
                try:
                    mr = (member.meta() or {}).get("root")
                finally:
                    member.db.close()
                if mr:
                    candidates.append(os.path.join(str(mr), rest))
            except Exception:  # noqa: BLE001
                pass
    candidates.append(file)
    return next((p for p in candidates if p and os.path.isfile(p)), None)


def _snippet(st: GraphStore, nid: str, root: str | None, max_lines: int) -> dict | None:
    res = Q.snippet(st, nid, max_lines=max_lines)
    if res.get("status") == "ok" and res.get("lines"):
        return {"id": nid, "file": res["file"], "start": res["start"], "end": res["end"],
                "lines": res["lines"], "truncated": res.get("truncated") or 0}
    n = st.node(nid)
    if not n or not n["file"] or not n["line"]:
        return None
    path = _linked_source(st, n["file"], root)
    if not path:
        return None
    end = n["end_line"] if (n["end_line"] and n["end_line"] >= n["line"]) else n["line"]
    got = _read_lines(path, n["line"], end, max_lines)
    if not got:
        return None
    return {"id": nid, "file": n["file"], "start": n["line"], "end": end,
            "lines": got["lines"], "truncated": got["truncated"]}


def _followups(task: str, starts: list[dict], omitted: dict) -> list[str]:
    cmds = []
    top = starts[0]["id"] if starts else None
    short = Q.short_id(top) if top else (task.split()[0] if task.split() else "NAME")
    if omitted.get("starting_points"):
        cmds.append(f'cg search {short} --db DB')
    if omitted.get("connections") and top:
        cmds.append(f"cg impact {short} --db DB")
        cmds.append(f"cg downstream {short} --db DB")
    if omitted.get("must_reuse"):
        cmds.append(f'cg reuse "{task}" --db DB')
    if omitted.get("tests") and top:
        cmds.append(f"cg tests {short} --db DB")
    if omitted.get("snippets") and top:
        cmds.append(f"cg snippet {top} --db DB")
    if not cmds and top:
        cmds.append(f"cg impact {short} --db DB")
    return cmds


def render(res: dict) -> str:
    """Markdown pack. Line count is the budget `brief` enforces."""
    lines = [f"# brief: {res.get('task') or ''}".rstrip()]
    seeds = []
    if res.get("files"):
        seeds.append("files " + ", ".join(res["files"]))
    if res.get("symbols"):
        seeds.append("symbols " + ", ".join(res["symbols"]))
    if seeds:
        lines.append("seeds: " + "; ".join(seeds))

    def section(title: str, rows: list[str], empty: str = "(none)") -> None:
        lines.append(f"## {title}")
        lines.extend(rows or [f"- {empty}"])

    start_rows = []
    for s in res.get("starting_points") or []:
        loc = f"{s['file']}:{s['line']}" if s.get("file") and s.get("line") else (s.get("file") or "?")
        start_rows.append(f"- `{Q.short_id(s['id'])}` ({s.get('kind')}) {loc} — {s.get('reason') or 'match'}")
    section("Starting points", start_rows, "nothing matched; try `cg search` with part of a name")

    conn_rows = []
    for c in res.get("connections") or []:
        loc = c.get("at") or (f"{c['file']}:{c['line']}" if c.get("file") and c.get("line") else "")
        repo = f" [{c['repo']}]" if c.get("repo") else ""
        edge = f" {c['edge']}" if c.get("edge") else ""
        conn_rows.append(
            f"- {c.get('role')}: `{c.get('name') or Q.short_id(c.get('id'))}`{edge}{repo}"
            + (f" {loc}" if loc else "")
            + (f" ← {Q.short_id(c['from'])}" if c.get("from") else "")
        )
    section("Connections & impact", conn_rows)

    reuse_rows = []
    for r in res.get("must_reuse") or []:
        loc = f"{r['file']}:{r['line']}" if r.get("file") and r.get("line") else "?"
        why = f" ({'; '.join(r['why'])})" if r.get("why") else ""
        reuse_rows.append(f"- `{r.get('name')}` ({r.get('kind')}) {loc}{why}")
    section("Must reuse", reuse_rows, "no similar helper stood out")

    test_rows = []
    for t in res.get("tests") or []:
        loc = f"{t['file']}:{t['line']}" if t.get("file") and t.get("line") else (t.get("file") or "?")
        test_rows.append(f"- `{t.get('name')}` {loc} ({t.get('via')})")
    section("Related tests", test_rows, "no indexed test reaches these starting points")

    if res.get("include_snippets"):
        lines.append("## Snippets")
        snippets = res.get("snippets") or []
        if not snippets:
            lines.append("- (none: source not readable, or snippets disabled by budget)")
        for sn in snippets:
            lines.append(f"### {sn.get('file')}:{sn.get('start')}-{sn.get('end')} `{Q.short_id(sn['id'])}`")
            body = sn.get("lines") or []
            width = max((len(str(no)) for no, _ in body), default=1)
            for no, text in body:
                lines.append(f"  {no:>{width}}| {text}")
            if sn.get("truncated"):
                lines.append(f"  … {sn['truncated']} more lines: cg snippet {sn['id']} --db DB")

    omitted = res.get("omitted") or {}
    if any(omitted.values()):
        bits = [f"{v} {k.replace('_', ' ')}" for k, v in omitted.items() if v]
        lines.append("## Truncation")
        lines.append("omitted " + ", ".join(bits) + " to stay within --max-lines.")
        for cmd in res.get("followups") or []:
            lines.append(f"- expand: `{cmd}`")
    budget = res.get("budget") or {}
    lines.append(f"budget: {budget.get('used', len(lines))}/{budget.get('limit', DEFAULT_MAX_LINES)} lines")
    return "\n".join(lines)


def _line_count(res: dict) -> int:
    return len(render(res).splitlines())


def _trim(res: dict) -> None:
    """Drop lowest-priority items until the Markdown pack fits `max_lines`."""
    limit = res["budget"]["limit"]
    omitted = res.setdefault("omitted", {"starting_points": 0, "connections": 0, "must_reuse": 0,
                                         "tests": 0, "snippets": 0})

    def over() -> bool:
        return _line_count(res) > limit

    # snippets: shrink bodies, then drop
    while over() and res.get("snippets"):
        last = res["snippets"][-1]
        body = last.get("lines") or []
        if len(body) > 4:
            drop = max(1, len(body) // 3)
            last["truncated"] = (last.get("truncated") or 0) + drop
            last["lines"] = body[:-drop]
        else:
            res["snippets"].pop()
            omitted["snippets"] += 1
    for key in ("tests", "must_reuse", "connections"):
        while over() and res.get(key):
            res[key].pop()
            omitted[key] += 1
    while over() and len(res.get("starting_points") or []) > 1:
        dropped = res["starting_points"].pop()
        omitted["starting_points"] += 1
        sid = dropped["id"]
        res["connections"] = [c for c in res.get("connections") or [] if c.get("from") != sid]
        res["snippets"] = [s for s in res.get("snippets") or [] if s.get("id") != sid]
    res["followups"] = _followups(res.get("task") or "", res.get("starting_points") or [], omitted)[:3]
    # the truncation footer itself costs lines: keep dropping until the pack fits
    guard = 0
    while over() and guard < 500:
        guard += 1
        if res.get("snippets"):
            last = res["snippets"][-1]
            body = last.get("lines") or []
            if len(body) > 1:
                last["lines"] = body[:-1]
                last["truncated"] = (last.get("truncated") or 0) + 1
            else:
                res["snippets"].pop()
                omitted["snippets"] += 1
        elif res.get("tests"):
            res["tests"].pop()
            omitted["tests"] += 1
        elif res.get("must_reuse"):
            res["must_reuse"].pop()
            omitted["must_reuse"] += 1
        elif res.get("connections"):
            res["connections"].pop()
            omitted["connections"] += 1
        elif len(res.get("starting_points") or []) > 1:
            res["starting_points"].pop()
            omitted["starting_points"] += 1
        elif res.get("followups"):
            res["followups"].pop()
        else:
            break
        res["followups"] = (res.get("followups") or _followups(
            res.get("task") or "", res.get("starting_points") or [], omitted))[:3]
    res["budget"]["used"] = _line_count(res)


def brief(st: GraphStore, task: str, *, files=None, symbols=None, max_lines: int = DEFAULT_MAX_LINES,
          include_snippets: bool = True, root: str | None = None) -> dict:
    """Build the starting-scope pack. Same dict feeds Markdown `render` and `--json`."""
    task = (task or "").strip()
    files, symbols = _as_list(files), _as_list(symbols)
    limit = _clamp_lines(max_lines)
    if root:
        root = str(Path(root).resolve())
    starts = _starting_points(st, task, files, symbols)[:START_LIMIT]
    connections = _connections(st, starts)[:CONN_LIMIT]
    caller_ids = {c["id"] for c in connections if c.get("role") in ("caller", "entry") and c.get("id")}
    reused = _must_reuse(st, task, starts, root, skip_ids=caller_ids, connections=connections)
    tests = _related_tests(st, starts, files, root)[:TEST_LIMIT]
    snippets = []
    if include_snippets:
        for s in starts[:SNIPPET_SYMBOLS]:
            if s.get("kind") == "concept" and not st.node(s["id"]):
                continue
            sn = _snippet(st, s["id"], root, SNIPPET_LINES)
            if sn:
                snippets.append(sn)
    res = {
        "task": task,
        "files": files,
        "symbols": symbols,
        "include_snippets": bool(include_snippets),
        "starting_points": starts,
        "connections": connections,
        "must_reuse": reused,
        "tests": tests,
        "snippets": snippets,
        "omitted": {"starting_points": 0, "connections": 0, "must_reuse": 0, "tests": 0, "snippets": 0},
        "followups": [],
        "budget": {"limit": limit, "used": 0},
        "repos": list((st.meta() or {}).get("repos") or []),
    }
    if not starts and task:
        res["hint"] = "nothing matched; try cg search with part of a name, or pass --files / --symbols"
    _trim(res)
    return res


def to_json(res: dict) -> str:
    return json.dumps(res, indent=1, default=str)
