"""`cg verify`: does a change do what its issue planned?

The plan is a fenced ```cg-plan block in the issue (falling back to the PR body), one item per line:

    change: Symbol            a symbol the change must modify
    add: Symbol               a symbol the change must add
    writes: table.column      the changed code (or what it calls) must write that column
    route: METHOD /path       the route must exist; `route+auth:` also needs an auth middleware
    test: TestClass::method   a test that must exist
    forbid: A -> B            no path from A to B may exist
    scope: glob               changed files allowed outside the items (scope creep is anything else)

Each item gets a status (done / missing / untested / violated / unclear) and the tests that reach it. The check
runs on the PR overlay by default (the graph plus the files changed since its commit, working tree included), so a
symbol the PR adds is found. The plan items map onto the `cg plan` engine (plans.Ctx resolution, forbid_status,
the route requirement check); this module only adds the issue-block format, the diff and the report.

`--draft` proposes a block from an issue's free text and the graph: mentioned symbols, tables, routes and tests,
their likely siblings and the tests that reach them.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from pathlib import Path

from . import query as Q
from .core.store import GraphStore

STATUSES = ("done", "missing", "untested", "violated", "unclear")
KINDS = ("change", "add", "writes", "route", "route+auth", "test", "forbid", "scope")
_BLOCK = re.compile(r"^[ \t]*(```|~~~)[ \t]*cg-plan[^\n]*\n(.*?)^[ \t]*\1[ \t]*$", re.M | re.S)
_LINE = re.compile(r"^\s*(?:[-*]\s+)?(change|add|writes|route\+auth|route|test|forbid|scope)\s*:\s*(.+?)\s*$", re.I)


class VerifyError(ValueError):
    pass


# ----------------------------------------------------------------------------------------------- input

def read_source(ref: str | None, what: str = "issue", root=None) -> dict | None:
    """{title, body, ref} of an issue / PR: a file path (offline), else a number or URL through `gh` (read-only)."""
    if not ref:
        return None
    p = Path(ref)
    if p.is_file():
        text = p.read_text(encoding="utf-8", errors="replace")
        title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.strip()), "")
        return {"title": title, "body": text, "ref": str(p)}
    if not re.fullmatch(r"#?\d+|https?://\S+", ref.strip()):
        raise VerifyError(f"--{what} {ref!r}: not a file, a number or a URL")
    cmd = ["gh", what if what == "issue" else "pr", "view", ref.strip().lstrip("#"), "--json", "title,body,number,url"]
    try:
        out = subprocess.run(cmd, cwd=str(root or os.getcwd()), capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise VerifyError(f"could not run gh for --{what} {ref}: {ex}") from None
    if out.returncode != 0:
        raise VerifyError(f"gh {what} view {ref} failed: {(out.stderr or '').strip().splitlines()[:1]}")
    d = json.loads(out.stdout or "{}")
    return {"title": d.get("title") or "", "body": d.get("body") or "", "ref": d.get("url") or ref}


def parse_block(text: str | None) -> list[dict] | None:
    """Items of the first ```cg-plan block, or None when the text has none."""
    m = _BLOCK.search(text or "")
    if not m:
        return None
    items = []
    for i, raw in enumerate(m.group(2).splitlines(), 1):
        line = raw.split(" #", 1)[0].strip() if " #" in raw else raw.strip()
        if not line or line.startswith("#"):
            continue
        mm = _LINE.match(line)
        if not mm:
            items.append({"kind": "unknown", "spec": line, "line": i})
            continue
        kind, spec = mm.group(1).lower(), mm.group(2).strip().strip("`")
        it = {"kind": kind, "spec": spec, "line": i}
        if kind == "forbid":
            a, sep, b = spec.partition("->")
            if not sep:
                it["kind"] = "unknown"
            else:
                it["from"], it["to"] = a.strip().strip("`"), b.strip().strip("`")
        items.append(it)
    return items


def to_plan(items: list[dict]) -> dict:
    """The block as a `cg plan` document (the shape plans.Ctx / forbid_status / check read)."""
    plan = {"plan_version": 1, "name": "verify", "status": "in_progress", "modify": [], "add_nodes": [], "forbid": [],
            "require": []}
    for i, it in enumerate(items):
        k = it["kind"]
        if k == "change":
            plan["modify"].append({"target": it["spec"], "intent": "planned change"})
        elif k == "forbid":
            plan["forbid"].append({"id": f"forbid-{i + 1}", "type": "path", "from": it["from"], "to": it["to"]})
        elif k in ("route", "route+auth"):
            plan["require"].append({"route": _route_spec(it["spec"]), "middleware": []})
    return plan


def _route_spec(spec: str) -> str:
    s = spec.strip()
    if s.startswith("route:"):
        return s
    verb, _, path = s.partition(" ")
    return f"route:{verb.upper()} {path.strip()}"


# ----------------------------------------------------------------------------------------------- check

def _resolve(cx, st, spec: str) -> list[str]:
    """Plan resolution first (exact ids, Class::method, table:, route:), then the CLI resolver (short names)."""
    r = cx.resolve(spec)
    ids = [i for i in r.get("ids") or [] if st.node(i)]
    if ids:
        return ids
    return [i for i in dict.fromkeys(Q.resolve_targets(st, spec)) if st.node(i)]


def _tid(nid: str) -> str:
    s = Q.short_id(nid)
    return s[5:] if s.startswith("test:") else s


def _test_names(rows: list[dict]) -> list[str]:
    out = []
    for t in rows:
        tid = t.get("test") or t.get("id") or ""
        out.append(_tid(tid) if tid else (t.get("name") or "?"))
    return list(dict.fromkeys(out))


def _tests_for(st, ids: list[str]) -> list[dict]:
    if not ids:
        return []
    cov = Q.tests_covering(st, "", targets=ids, near_depth=3)
    return [t for k in ("direct", "transitive", "ui") for t in cov.get(k) or []]


_TEST_FILE_EXT = (".php", ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".dart", ".kt", ".java", ".swift", ".go", ".rb")


def test_ids(st, spec: str) -> tuple[list[str], str]:
    """Test cases a `test:` line names, and its form: `Class::method` (method), `ClassName` / `Ns\\ClassName` (any test
    method of that class: class) or `tests/path/File.php` (any test in that file: file)."""
    spec = spec.strip().strip("`")
    m = re.fullmatch(r"(?P<file>[^#]+\.(?:spec|test|e2e-spec|e2e|cy)\.[cm]?[jt]sx?)#(?P<title>.+)", spec)
    if m:       # `e2e/foo.spec.ts#some_title` (title may be a glob `prefix*`, or `describe > test`)
        path = m["file"].lstrip("./").replace("%", "").replace("_", "\\_")
        pat = m["title"].strip().replace("%", "\\%").replace("_", "\\_")
        glob = "*" in pat
        like = pat.replace("*", "%") if glob else "%" + pat + "%"
        rows = st.q("SELECT id, name, file FROM nodes WHERE kind='test' AND (file=? OR file LIKE ?) AND "
                    "(name LIKE ? ESCAPE '\\' OR id LIKE ? ESCAPE '\\') ORDER BY file, line",
                    (path, "%/" + path, like, "%" + like))
        t = m["title"].strip()
        exact = [r["id"] for r in rows if not glob and (r["name"] == t or (r["name"] or "").endswith(" > " + t))]
        return (exact or [r["id"] for r in rows]), "case"
    if "/" in spec or spec.endswith(_TEST_FILE_EXT):
        path = spec.lstrip("./")
        rows = st.q("SELECT id FROM nodes WHERE kind='test' AND (file=? OR file LIKE ?) ORDER BY file, line",
                    (path, "%/" + path.replace("%", "").replace("_", "\\_")))
        return [r["id"] for r in rows if r["id"]], "file"
    if "::" in spec or "." in spec.strip(".") and not spec[:1].isupper():
        tail = re.split(r"::|\.", spec)[-1]
        rows = st.q("SELECT id FROM nodes WHERE kind='test' AND (id LIKE ? OR name=?)", (f"%{tail}", tail))
        want = spec.replace(".", "::").lstrip("\\")
        exact = [r["id"] for r in rows if r["id"].endswith(want) or r["id"].replace("\\", "::").endswith(want)]
        return (exact or [r["id"] for r in rows]), "method"
    cls = spec.lstrip("\\")
    out = []
    for r in st.q("SELECT id, file, line FROM nodes WHERE kind='test' ORDER BY file, line"):
        body = r["id"][5:] if r["id"].startswith("test:") else r["id"]
        owner = body.rsplit("::", 1)[0] if "::" in body else body.rsplit(".", 1)[0]
        if owner == cls or owner.endswith("\\" + cls) or owner.endswith("." + cls) or owner.endswith("/" + cls):
            out.append(r["id"])
    return out, "class"


def _skip_change(c: dict) -> str | None:
    """Why an unplanned change is left out of the default list (None: it is listed)."""
    f = c.get("file") or ""
    if c["kind"] in ("property", "constant", "enum_case"):
        return c["kind"] + "s" if c["kind"] != "property" else "properties"
    if c["kind"] == "test" or c["id"].startswith("test:") or _is_test_path(f):
        return "tests"
    if _is_migration(f):
        return "migrations"
    return None


def _is_test_path(f: str) -> bool:
    return bool(re.search(r"(^|/)(tests?|__tests__|spec|specs)/|(Test|_test|\.test|\.spec)\.[a-z]+$", f or ""))


def _is_migration(f: str) -> bool:
    return bool(re.search(r"(^|/)(migrations?|database/migrations)/", f or ""))


def _in_scope(path: str | None, globs: list[str], member: str | None = None) -> bool:
    """`member`: on a linked graph, files are `<member>/<path>`; a glob matches relative to the member too."""
    if not path:
        return False
    paths = [path]
    if member and path.startswith(member + "/"):
        paths.append(path[len(member) + 1:])
    globs = [g[len(member) + 1:] if member and g.startswith(member + "/") else g for g in globs] + list(globs)
    return any(fnmatch.fnmatch(p, g) or fnmatch.fnmatch(p, g.rstrip("/") + "/*")
               or p.startswith(g.rstrip("*").rstrip("/") + "/") for p in paths for g in globs)


def verify(st: GraphStore, main_st: GraphStore, db: str, root, items: list[dict], *, base: str | None = None,
           overlay: dict | None = None, source: dict | None = None, phpunit: bool = True, strict: bool = False,
           all_changes: bool = False, siblings_limit: int | None = None, new_only: bool = False) -> dict:
    """The report: {items: [{kind, spec, status, why, at, tests}], unplanned, siblings, phpunit_command, ok, ...}.
    `st` answers (the overlay DB, or the graph), `main_st` is the graph (to tell what the PR adds)."""
    from . import diff_impact as DI
    from .plans import Ctx, forbid_status, loc
    from .fresh import graph_commit
    plan = to_plan(items)
    cx = Ctx(st, plan)
    gsha = graph_commit(main_st, db, root)
    base = base or gsha or "HEAD"
    try:
        from .config import load as load_config
        dup_on = ((load_config(root) or {}).get("diff_impact") or {}).get("duplicates", True)
    except Exception:          # noqa: BLE001 - a bad .cg.yaml is reported by the commands that read it
        dup_on = True
    di = DI.diff_impact(st, db, root, base, None, limit=0, tests=True, phpunit=False, overlay=overlay,
                        main_st=main_st if overlay is not None else None, duplicates=dup_on)
    changed = [c for c in di["changed"] if not c.get("new")]
    new_names = {(c.get("name") or ""): c for c in di["changed"] if c.get("new")}
    changed_ids = {c["id"] for c in changed}
    changed_files = {f["path"] for f in di["files"]}
    callees = {r["id"] for r in di["callees"]}
    out_items, claimed, test_rows_all = [], set(), []
    scope_globs = [it["spec"] for it in items if it["kind"] == "scope"]
    for it in items:
        k, spec = it["kind"], it["spec"]
        row = {"kind": k, "spec": spec, "status": "unclear", "why": "", "at": None, "tests": []}
        if k == "scope":
            continue
        if k == "unknown":
            row["why"] = "not a cg-plan line (change: / add: / writes: / route: / route+auth: / test: / forbid: / scope:)"
            out_items.append(row)
            continue
        if k in ("change", "add"):
            ids = _resolve(cx, st, spec)
            short = re.split(r"[.:\\#]", spec)[-1]
            if not ids and short in new_names:
                n = new_names[short]
                row.update(status="done" if k == "add" else "unclear", at=loc(n["file"], n["line"]),
                           why="new in the PR (not indexed: run with the overlay to check its callers and tests)")
                out_items.append(row)
                continue
            if not ids:
                row["why"] = "no symbol of that name in the graph or the PR" if k == "change" else "not added: no such symbol at head"
                row["status"] = "missing" if k == "add" else "unclear"
                out_items.append(row)
                continue
            hit = [i for i in ids if i in changed_ids]
            n = st.node((hit or ids)[0])
            row["at"] = loc(n["file"], n["line"]) if n else None
            if k == "add":
                in_main = [i for i in ids if main_st.node(i)]
                if overlay is not None and in_main and not hit:
                    row.update(status="missing", why="already in the graph and not changed by the PR")
                elif hit or not in_main or overlay is None:
                    row.update(status="done", why="new in the PR" if not in_main else "changed by the PR")
                else:
                    row.update(status="missing", why="not changed by the PR")
            else:
                row.update(status="done" if hit else "missing", why="changed by the PR" if hit else "not changed by the PR")
            claimed.update(hit or ())
            tr = _tests_for(st, hit or ids)
            test_rows_all += tr
            row["tests"] = _test_names(tr)
            if row["status"] == "done" and not row["tests"]:
                row["status"], row["why"] = "untested", row["why"] + "; no test reaches it"
        elif k == "writes":
            col = spec if spec.startswith("column:") else f"column:{spec}"
            if not st.node(col) and not st.q("SELECT 1 FROM edges WHERE dst=? LIMIT 1", (col,)):
                row["why"] = "no such column in the graph (check the table.column name)"
                out_items.append(row)
                continue
            ws = st.q("SELECT src, file, line FROM edges WHERE dst=? AND kind='WRITES_COLUMN' ORDER BY file, line", (col,))
            mine = [w for w in ws if w["src"] in changed_ids or w["src"] in callees]
            if mine:
                row.update(status="done", at=loc(mine[0]["file"], mine[0]["line"]),
                           why=f"written by {Q.short_id(mine[0]['src'])}")
                claimed.update(w["src"] for w in mine if w["src"] in changed_ids)
                tr = _tests_for(st, [mine[0]["src"]])
                test_rows_all += tr
                row["tests"] = _test_names(tr)
                if not row["tests"]:
                    row["status"], row["why"] = "untested", row["why"] + "; no test reaches the writer"
            else:
                row.update(status="missing", why=(f"{len(ws)} writer(s) in the graph, none changed by the PR"
                                                  if ws else "nothing writes it"))
        elif k in ("route", "route+auth"):
            rs = _route_spec(spec)
            ids = [i for i in _resolve(cx, st, rs) if i.startswith("route:")]
            if not ids:
                row.update(status="missing", why="no such route at head")
                out_items.append(row)
                continue
            n = st.node(ids[0])
            row["at"] = loc(n["file"], n["line"]) if n else None
            mw = json.loads((n or {})["attrs"] or "{}").get("middleware") or [] if n else []
            if k == "route+auth" and not any(re.match(r"(auth|can|sanctum|jwt|role|permission|verified)", str(m), re.I) for m in mw):
                row.update(status="violated", why="no auth middleware on the route" + (f" (has: {', '.join(map(str, mw))})" if mw else ""))
            else:
                row.update(status="done", why="route exists" + (f"; middleware: {', '.join(map(str, mw))}" if mw else ""))
            claimed.update(ids)
            tr = _tests_for(st, ids)
            test_rows_all += tr
            row["tests"] = _test_names(tr)
            if row["status"] == "done" and not row["tests"]:
                row["status"], row["why"] = "untested", row["why"] + "; no test requests it"
        elif k == "test":
            ids, form = test_ids(st, spec)
            if not ids and form == "method":
                ids = [i for i in _resolve(cx, st, spec) if i.startswith("test:") or (st.node(i) or {})["kind"] in ("method", "function", "test")]
            if ids:
                n = st.node(ids[0])
                why = "test exists" if form in ("method", "case") else f"{len(ids)} test(s) in that {form}"
                row.update(status="done", at=loc(n["file"], n["line"]) if n else None, why=why, tests=[_tid(i) for i in ids])
                claimed.update(ids)
                for i in ids:
                    m = st.node(i)
                    test_rows_all.append({"test": i if i.startswith("test:") else f"test:{spec}", "file": m["file"] if m else None,
                                          "name": m["name"] if m else spec})
            else:
                row.update(status="missing", why=f"no such test {form} at head")
        elif k == "forbid":
            f = next(x for x in plan["forbid"] if x["from"] == it["from"] and x["to"] == it["to"])
            if not cx.resolve(f["from"])["ids"] or not cx.resolve(f["to"])["ids"]:
                row["why"] = "one side does not resolve"
            else:
                s = forbid_status(cx, f)
                row.update(status="violated" if s["present"] else "done",
                           why=f"path exists: {s.get('chain')}" if s["present"] else "no path")
        out_items.append(row)
    # extras: what changed outside the plan, siblings the plan names but the PR leaves alone
    unplanned_all = [c for c in changed if c["id"] not in claimed and c["kind"] not in ("class", "interface", "trait", "enum")]
    skipped: dict[str, int] = {}
    unplanned = []
    for c in unplanned_all:
        why = None if all_changes else _skip_change(c)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
        else:
            unplanned.append(c)
    # tests and migrations are never scope creep, even when listed (--all-changes)
    member = None
    meta = st.meta() or {}
    if meta.get("repos"):
        try:
            from .overlay import pick_member
            member = (overlay or {}).get("member") or pick_member(meta, Path(root).resolve())
        except Exception:  # noqa: BLE001 - not a member checkout: match as stored
            member = None
    creep = [c for c in unplanned if scope_globs and not _in_scope(c.get("file"), scope_globs, member)
             and _skip_change(c) not in ("tests", "migrations")]
    seeds = []
    for it in out_items:
        if it["kind"] != "change":
            continue
        for nid in _resolve(cx, st, it["spec"])[:3]:
            n = st.node(nid)
            if n and nid not in {x["id"] for x in seeds}:
                seeds.append({"id": nid, "kind": n["kind"], "file": n["file"], "line": n["line"]})
    planned_adds = {re.split(r"[.:\\#]", it["spec"])[-1] for it in items if it["kind"] == "add"}
    dups = [d for d in di.get("duplicates") or []]
    for d in dups:
        d["planned"] = d["new_name"].split("::")[-1].split(" ")[0] in planned_adds
    sib_rows = DI.siblings_not_changed(st, seeds)
    sib_rows = [r for r in sib_rows if r["id"] not in changed_ids]
    shown, sib_more = DI.cap_siblings(sib_rows, DI.SIB_LIMIT if siblings_limit is None else siblings_limit)
    sibs = [{"id": r["id"], "of": ", ".join(r["of"]), "at": loc(r.get("file"), r.get("line")), "why": "; ".join(r["why"]),
             "rank": r["rank"]} for r in shown]
    rows_by_file = {}
    for t in test_rows_all:
        if not t.get("file"):
            continue
        b = rows_by_file.setdefault(t["file"], {"file": t["file"], "cases": []})
        if t.get("test"):
            b["cases"].append({"id": t["test"], "name": t.get("name")})
    php = DI.phpunit_line(root, list(rows_by_file.values())) if phpunit else None
    member_prefix = member + "/" if member else ""
    counts = {s: sum(1 for i in out_items if i["status"] == s) for s in STATUSES}
    ok = counts["missing"] == 0 and counts["violated"] == 0 and not creep and not (strict and counts["untested"])
    out = {"source": source, "base": base, "graph": (gsha or "")[:8] or None, "freshness": DI.freshness_line(di["freshness"]),
            "overlay": ({"files": len(overlay.get("files") or []), "uncommitted": overlay.get("uncommitted", 0)} if overlay else None),
            "changed_files": sorted(changed_files), "items": out_items, "counts": counts,
            "unplanned": [{"id": c["id"], "name": c["name"], "kind": c["kind"], "at": loc(c["file"], c["line"]),
                           "outside_scope": c in creep} for c in unplanned],
            "unplanned_skipped": skipped, "scope": scope_globs, "scope_creep": len(creep), "siblings": sibs,
            "duplicates": dups, "siblings_total": len(sib_rows), "siblings_more": sib_more, "phpunit_command": php, "strict": strict, "ok": ok}
    try:
        from .prbase import mark_verify
        mark_verify(out, st, root, base, None, member_prefix, member, new_only)
    except Exception:      # noqa: BLE001 - the marks must never break the plan check
        pass
    return out


# ----------------------------------------------------------------------------------------------- draft

_SYM = re.compile(r"`([^`\n]{2,120})`|\b([A-Z][A-Za-z0-9_]*(?:\\[A-Z][A-Za-z0-9_]*)*(?:::|->|\.)[A-Za-z_][A-Za-z0-9_]*)\b"
                  r"|\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b")
_ROUTE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[\w\-/{}.:]*)")
_COL = re.compile(r"\b([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)\b")


_FILEREF = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:php|ts|tsx|js|jsx|vue|py|kt|java|swift|dart|go|rb))"
                      r"(?::(\d+)(?:-(\d+))?)?")
_SNAKE = re.compile(r"(?<![\w.$/-])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?![\w(/-])")
_UPPER = re.compile(r"(?<![\w.$/-])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?![\w(/-])")
_PASCAL = re.compile(r"(?<![\w\\$/.-])([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)(?![\w/-])")
CODE_KINDS = ("method", "function", "class", "constant", "enum_case", "test", "composable", "component", "store",
              "interface", "trait", "enum", "command", "job", "listener", "event")
TEST_CAP = 3


def _enclosing(st, path: str, start: int | None, end: int | None) -> list[str]:
    """Symbols of a file a `path:line` / `path:a-b` reference points into (innermost first); the file's top-level
    symbols without a line."""
    path = path.lstrip("./")
    rows = st.q("SELECT id, kind, file, line, end_line FROM nodes WHERE (file=? OR file LIKE ?) AND line IS NOT NULL",
                (path, "%/" + path))
    rows = [r for r in rows if r["kind"] in ("method", "function", "class", "interface", "trait", "enum", "component",
                                             "composable", "test")]
    if not rows:
        return []
    if start is None:
        tops = [r for r in rows if r["kind"] in ("class", "interface", "trait", "enum", "component", "composable")]
        return [r["id"] for r in (tops or rows)[:2]]
    end = end or start
    hit = [r for r in rows if r["line"] <= end and (r["end_line"] or r["line"]) >= start]
    hit.sort(key=lambda r: ((r["end_line"] or r["line"]) - r["line"], r["line"]))
    # the innermost callable, else the class around the lines
    calls = [r for r in hit if r["kind"] in ("method", "function", "test")]
    return [r["id"] for r in (calls or hit)[:2]]


def _by_name(st, tok: str) -> list[str]:
    """Code symbols for a mention: the CLI resolver, then an exact FQN suffix / name match (Class::method, ClassName,
    Vue / Nuxt component names)."""
    ids = [i for i in dict.fromkeys(Q.resolve_targets(st, tok)) if st.node(i)]
    ids = [i for i in ids if (st.node(i) or {})["kind"] in CODE_KINDS]
    if ids:
        return ids
    if "::" in tok:
        cls, _, m = tok.rpartition("::")
        cls = cls.split("\\")[-1]
        rows = st.q("SELECT id, fqn FROM nodes WHERE name=? AND kind IN ('method','function','constant','enum_case','test')", (m,))
        return [r["id"] for r in rows if (r["fqn"] or r["id"]).split("::")[0].split("\\")[-1] == cls]
    rows = st.q("SELECT id, kind FROM nodes WHERE name=? AND kind IN ('class','interface','trait','enum','component',"
                "'composable','store','command','job','event','listener')", (tok,))
    return [r["id"] for r in rows]


def ranked_tests(st, nid: str, limit: int = TEST_CAP) -> list[str]:
    """The most direct tests of one symbol: a test class named after its class first, then direct calls from a test,
    then by hop count."""
    cov = Q.tests_covering(st, "", targets=[nid], near_depth=3)
    n = dict(st.node(nid) or {})
    fq = n.get("fqn") or nid.split(":", 1)[-1]
    if "::" in fq:
        fq = fq.split("::")[0]
    elif n.get("kind") in ("method", "test"):
        fq = fq.rsplit(".", 1)[0]
    cls = fq.split("\\")[-1].split(".")[-1].split("/")[-1]
    named = {cls + "Test", cls + "Tests", "Test" + cls}
    scored = {}
    for key, base in (("direct", 1), ("transitive", 2), ("ui", 4)):
        for t in cov.get(key) or []:
            tid = t.get("test")
            if not tid:
                continue
            owner = tid[5:].rsplit("::", 1)[0].split("\\")[-1].split(".")[-1] if "::" in tid else ""
            score = 0 if owner in named else base * 10 + int(t.get("app_depth") or t.get("depth") or 0)
            scored[tid] = min(score, scored.get(tid, 999))
    return [t for t, _ in sorted(scored.items(), key=lambda x: (x[1], x[0]))[:limit]]


def draft(st: GraphStore, text: str, *, max_siblings: int = 8) -> dict:
    """A proposed cg-plan block from free text: {block, lines: [{kind, spec, why}], unresolved}. Resolves routes,
    `path/File.php:12-30` references (to the enclosing symbols), backticked / PascalCase / Class::method names, bare
    snake_case names (columns, config / env keys) and UPPER_CASE constants or env keys."""
    from .plans import Ctx
    from . import diff_impact as DI
    cx = Ctx(st, {})
    lines, seen, unresolved = [], set(), []

    def add(kind, spec, why):
        key = (kind, spec)
        if key not in seen:
            seen.add(key)
            lines.append({"kind": kind, "spec": spec, "why": why})

    text = text or ""
    code_ids: list[str] = []

    def change(i: str, why: str = "mentioned"):
        n = st.node(i)
        if not n:
            return
        if n["kind"] == "test" or i.startswith("test:"):
            add("test", _tid(i), "mentioned test")
        else:
            add("change", n["fqn"] or Q.short_id(i), why)
            if i not in code_ids:
                code_ids.append(i)

    for m in _ROUTE.finditer(text):
        path = m.group(2).rstrip(".,;:)")
        rs = f"route:{m.group(1)} {path}"
        ids = [i for i in Q.resolve_targets(st, rs) if i.startswith("route:")] or [i for i in cx.resolve(rs)["ids"] if i.startswith("route:")]
        if ids:
            n = st.node(ids[0])
            mw = json.loads(n["attrs"] or "{}").get("middleware") or [] if n else []
            add("route+auth" if any(str(x).startswith("auth") for x in mw) else "route", f"{m.group(1)} {path}", "mentioned")
        else:
            unresolved.append(f"{m.group(1)} {path}")
    # path/File.php:362-370 and File.php:362
    for m in _FILEREF.finditer(text):
        path, a, b = m.group(1), m.group(2), m.group(3)
        ids = _enclosing(st, path, int(a) if a else None, int(b) if b else None)
        if ids:
            for i in ids:
                change(i, f"at {m.group(0)}")
        elif a:
            unresolved.append(m.group(0))
    syms = []
    for m in _SYM.finditer(text):
        tok = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if not tok or tok.startswith(("http", "/", "$ ", "cg ")) or " " in tok and "::" not in tok or _FILEREF.fullmatch(tok):
            continue
        syms.append(tok.replace("->", "::").rstrip("()"))
    bare = {m.group(1) for m in _PASCAL.finditer(text)} - set(syms)     # prose words: never reported as unresolved
    syms += sorted(bare)
    for m in _COL.finditer(text):
        col = f"column:{m.group(1)}.{m.group(2)}"
        if st.node(col):
            add("writes", f"{m.group(1)}.{m.group(2)}", "mentioned column") if st.q(
                "SELECT 1 FROM edges WHERE dst=? AND kind='WRITES_COLUMN' LIMIT 1", (col,)) else None
    words = set()
    for tok in dict.fromkeys(syms):
        col = f"column:{tok}" if "." in tok and tok.islower() else None
        if col and st.node(col):
            add("writes", tok, "mentioned column")
            continue
        if re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+", tok):
            words.add(tok)            # a backticked snake_case / UPPER_CASE name: column / config / constant below
            continue
        ids = _by_name(st, tok)
        if not ids:
            if re.search(r"[A-Z]|::|_", tok) and tok not in bare:
                unresolved.append(tok)
            continue
        if len(ids) > 3 and "::" not in tok:      # a bare class: its class node, not every method
            ids = [i for i in ids if not i.startswith("method:")] or ids[:3]
        for i in ids[:3]:
            change(i)
    words |= {m.group(1) for m in _SNAKE.finditer(text)} | {m.group(1) for m in _UPPER.finditer(text)}
    for w in sorted(words):
        hit = False
        cols = [r["id"] for r in st.q("SELECT id FROM nodes WHERE kind='column' AND name=? ORDER BY id", (w,))]
        for col in cols[:3]:
            hit = True
            spec = col.split(":", 1)[1]
            if st.q("SELECT 1 FROM edges WHERE dst=? AND kind='WRITES_COLUMN' LIMIT 1", (col,)):
                add("writes", spec, f"mentioned column {w}")
            else:
                for r in st.q("SELECT DISTINCT src FROM edges WHERE dst=? AND kind IN ('READS_COLUMN','MENTIONS_COLUMN') "
                              "ORDER BY src LIMIT 2", (col,)):
                    change(r["src"], f"reads column {spec}")
        keys = st.q("SELECT id FROM nodes WHERE kind IN ('config','env') AND (name=? OR id LIKE ?) ORDER BY id LIMIT 3",
                    (w, f"%.{w}"))
        for k in keys:
            hit = True
            for r in st.q("SELECT DISTINCT src FROM edges WHERE dst=? AND kind IN ('READS_CONFIG','READS_ENV') "
                          "ORDER BY src LIMIT 2", (k["id"],)):
                change(r["src"], f"reads {Q.short_id(k['id'])}")
        for r in st.q("SELECT id FROM nodes WHERE kind IN ('constant','enum_case') AND name=? ORDER BY id LIMIT 3", (w,)):
            hit = True
            change(r["id"], "mentioned constant")
        if not hit and "_" in w and (w.isupper() or len(w) > 6):
            unresolved.append(w)
    # siblings of the mentioned code, strongest first
    seeds = [{"id": i, "kind": (st.node(i) or {})["kind"]} for i in code_ids]
    for r in DI.siblings_not_changed(st, seeds)[:max_siblings]:
        n = st.node(r["id"])
        if n and r["rank"] >= DI.RANK["writes"]:
            add("change", n["fqn"] or Q.short_id(r["id"]), f"sibling of {r['of'][0]} ({r['why'][0]})")
    for i in code_ids:
        for t in ranked_tests(st, i):
            add("test", _tid(t), f"reaches {Q.short_id(i)}")
    body = []
    for ln in lines:
        body.append(f"{ln['kind']}: {ln['spec']}" + (f"  # {ln['why']}" if ln["why"] != "mentioned" else ""))
    for u in dict.fromkeys(unresolved):
        body.append(f"# unresolved: {u}")
    if not lines:
        body.append("# nothing in the text resolved; add change: / add: / writes: / route: / test: lines by hand")
    block = "```cg-plan\n" + "\n".join(body) + "\n```"
    return {"block": block, "lines": lines, "unresolved": list(dict.fromkeys(unresolved))}


# ----------------------------------------------------------------------------------------------- rendering

def _cell(s) -> str:
    return str(s if s not in (None, "") else "-").replace("|", "\\|").replace("\n", " ")


def _tests_cell(tests: list[str], full: bool) -> str:
    if full or len(tests) <= TEST_CAP:
        return ", ".join(tests)
    return f"{len(tests)}: " + ", ".join(tests[:TEST_CAP]) + " …"


def _skipped_line(res: dict) -> str | None:
    sk = res.get("unplanned_skipped") or {}
    if not sk:
        return None
    return ("not listed: " + ", ".join(f"{n} {k}" for k, n in sorted(sk.items())) + " changed (--all-changes to show)")


def _old(r: dict) -> str:
    return " [already on base]" if r.get("since") == "already on base" else ""


def render_md(res: dict, full: bool = False) -> str:
    from . import diff_impact as DI
    from .prbase import header as _since_header
    out = ["## Plan check", ""]
    if res.get("source"):
        out.append(f"Plan from {res['source'].get('ref')}" + (f" ({res['source']['from']})" if res["source"].get("from") else ""))
    out.append(f"`{res['freshness']}`")
    if _since_header(res):
        out.append(_since_header(res))
    if res.get("overlay"):
        out.append(f"Overlay: {res['overlay']['files']} changed file(s); overlay includes {res['overlay']['uncommitted']} "
                   "uncommitted/untracked file(s).")
    c = res["counts"]
    out += ["", " · ".join(f"{k} {c[k]}" for k in STATUSES) + f" · scope creep {res['scope_creep']}"
            + (" · **OK**" if res["ok"] else " · **NOT OK**"), "",
            "| # | Item | Status | Where | Tests | Why |", "|---|---|---|---|---|---|"]
    for n, it in enumerate(res["items"], 1):
        out.append(f"| {n} | `{_cell(it['kind'])}: {_cell(it['spec'])}` | {it['status']} | {_cell(it['at'])} | "
                   f"{_cell(_tests_cell(it['tests'], full))} | {_cell(it['why'] + _old(it))} |")
    if res["unplanned"]:
        out += ["", "### Unplanned changes", ""]
        out += [f"- `{u['name']}` ({u['kind']}) {u['at']}" + (" **outside scope**" if u["outside_scope"] else "")
                + _old(u) for u in res["unplanned"]]
    if _skipped_line(res):
        out += ["", _skipped_line(res)]
    if res.get("duplicates"):
        from .reuse import dup_line
        out += ["", "### Possible duplicates", ""]
        out += [f"- {dup_line(d)}" + ("" if d.get("planned") else " **(unplanned duplicate)**") + _old(d)
                for d in res["duplicates"]]
    if res["siblings"]:
        out += ["", f"### Siblings not changed ({DI.sib_count(len(res['siblings']), res.get('siblings_total', len(res['siblings'])))})", ""]
        out += [f"- `{Q.short_id(s['id'])}` {s['at']} (sibling of `{s['of']}`: {s.get('why') or ''})" + _old(s)
                for s in res["siblings"]]
        if res.get("siblings_more"):
            out.append(f"- … {res['siblings_more']} more (--siblings-limit 0 for all)")
    if res.get("phpunit_command") and not res["phpunit_command"].startswith("("):
        out += ["", "### Tests to run", "", "```", res["phpunit_command"], "```"]
    return "\n".join(out)


def render_text(res: dict, full: bool = False) -> str:
    from .prbase import header as _since_header
    out = [res["freshness"]]
    if _since_header(res):
        out.append(_since_header(res))
    if res.get("overlay"):
        out.append(f"overlay includes {res['overlay']['uncommitted']} uncommitted/untracked files")
    for it in res["items"]:
        out.append(f"{it['status']:<9} {it['kind']}: {it['spec']}  {it['at'] or ''}  {it['why']}" + _old(it)
                   + (f"  tests: {_tests_cell(it['tests'], full)}" if it["tests"] else ""))
    for u in res["unplanned"]:
        out.append(f"unplanned {u['name']} ({u['kind']}) {u['at']}" + ("  outside scope" if u["outside_scope"] else "")
                   + _old(u))
    if _skipped_line(res):
        out.append(_skipped_line(res))
    for d in res.get("duplicates") or []:
        from .reuse import dup_line
        out.append(f"duplicate {dup_line(d)}" + ("" if d.get("planned") else "  (unplanned duplicate)") + _old(d))
    for s in res["siblings"]:
        out.append(f"sibling   {Q.short_id(s['id'])} {s['at']} (of {s['of']}) not changed: {s.get('why') or ''}" + _old(s))
    if res.get("siblings_more"):
        out.append(f"sibling   … {res['siblings_more']} more (--siblings-limit 0 for all)")
    if res.get("phpunit_command"):
        out.append(res["phpunit_command"])
    c = res["counts"]
    out.append(("ok" if res["ok"] else "NOT OK") + ": " + ", ".join(f"{c[k]} {k}" for k in STATUSES)
               + f", {res['scope_creep']} outside scope")
    return "\n".join(out)


DB_CANDIDATES = ("out/graph.db", ".codegraph/graph.db", "graph.db", "out/cg.db")


def find_db(root=None) -> str | None:
    """`--db` when it is not given: the first of DB_CANDIDATES under --root, the checkout you are in, or the cwd."""
    from .overlay import _toplevel
    bases = [root] if root else []
    top = _toplevel(os.getcwd())
    bases += [b for b in (top, os.getcwd()) if b]
    for b in dict.fromkeys(bases):
        for c in DB_CANDIDATES:
            p = os.path.join(str(b), c)
            if os.path.isfile(p) and os.path.getsize(p) > 0:
                return p
    return None


def run(db: str | None, issue: str | None, pr: str | None = None, *, root=None, base: str | None = None, use_overlay: bool = True,
        draft_mode: bool = False, issue_text: str | None = None, pr_text: str | None = None, quiet: bool = False,
        warn=None, strict: bool = False, all_changes: bool = False, siblings_limit: int | None = None, new_only: bool = False, pr_head: bool = False) -> dict:
    """Shared by the CLI and MCP: {"mode": "draft", ...draft} or {"mode": "verify", ...report}. Raises VerifyError."""
    from .overlay import OverlayError, build, default_root
    db = db or find_db(root)
    if not db:
        raise VerifyError("no graph found: give --db (looked for out/graph.db, .codegraph/graph.db, graph.db)")
    if not os.path.isfile(db) or os.path.getsize(db) == 0:
        raise VerifyError(f"no graph at {db}: run `cg index` first")
    main_st = GraphStore(db)
    root = str(root or default_root((main_st.meta() or {}).get("root")))
    src = {"title": "", "body": issue_text, "ref": "issue text"} if issue_text is not None else read_source(issue, "issue", root)
    from .prhead import pr_number as pr_number_of
    try:
        prs = {"title": "", "body": pr_text, "ref": "PR text"} if pr_text is not None else read_source(pr, "pr", root)
    except VerifyError:
        if not (pr_number_of(pr) and issue):
            raise
        prs = None      # --pr-head only needs the PR number; the plan comes from the issue
    if src is None and prs is None:
        raise VerifyError("give --issue (a number, a URL or a file) or --pr")
    if pr_head:
        from .prhead import PrHeadError, PrWorktree, pr_number
        if pr_number(pr):
            try:
                with PrWorktree(root, pr) as wt:
                    res = run(db, issue, pr, root=str(wt.member_root), base=base, use_overlay=use_overlay,
                              draft_mode=draft_mode, issue_text=issue_text, pr_text=pr_text, quiet=quiet, warn=warn,
                              strict=strict, all_changes=all_changes, siblings_limit=siblings_limit, new_only=new_only,
                              pr_head=False)
            except PrHeadError as ex:
                raise VerifyError(str(ex)) from None
            res["pr_head"] = {"pr": wt.num, "sha": wt.sha[:8]}
            return res
        (warn or (lambda m: None))("--pr is not a PR number or URL; checking the current checkout")
    ov, st = None, main_st
    if use_overlay:
        try:
            ov = build(db, root, None, quiet=quiet)
            st = GraphStore(ov["db"])
        except OverlayError as ex:
            (warn or (lambda m: None))(f"overlay failed ({ex}); checking against the graph without it")
    if draft_mode:
        text = "\n\n".join(x["title"] + "\n" + (x["body"] or "") for x in (src, prs) if x)
        return {"mode": "draft", **draft(st, text)}
    items, origin = None, None
    for x, label in ((src, "issue"), (prs, "PR body")):
        if x and items is None:
            items = parse_block(x["body"])
            origin = (x, label) if items is not None else origin
    if items is None:
        raise VerifyError("no ```cg-plan block in the issue or the PR body; run with --draft to propose one")
    res = verify(st, main_st, db, root, items, base=base, overlay=ov,
                 source={"ref": origin[0]["ref"], "from": origin[1]}, strict=strict, all_changes=all_changes,
                 siblings_limit=siblings_limit, new_only=new_only)
    return {"mode": "verify", **res}
