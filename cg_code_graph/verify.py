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


def _in_scope(path: str | None, globs: list[str]) -> bool:
    return bool(path) and any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, g.rstrip("/") + "/*")
                              or path.startswith(g.rstrip("*").rstrip("/") + "/") for g in globs)


def verify(st: GraphStore, main_st: GraphStore, db: str, root, items: list[dict], *, base: str | None = None,
           overlay: dict | None = None, source: dict | None = None, phpunit: bool = True) -> dict:
    """The report: {items: [{kind, spec, status, why, at, tests}], unplanned, siblings, phpunit_command, ok, ...}.
    `st` answers (the overlay DB, or the graph), `main_st` is the graph (to tell what the PR adds)."""
    from . import diff_impact as DI
    from .plans import Ctx, forbid_status, loc
    from .fresh import graph_commit
    plan = to_plan(items)
    cx = Ctx(st, plan)
    gsha = graph_commit(main_st, db)
    base = base or gsha or "HEAD"
    di = DI.diff_impact(st, db, root, base, None, limit=0, tests=True, phpunit=False, overlay=overlay,
                        main_st=main_st if overlay is not None else None)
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
            ids = [i for i in _resolve(cx, st, spec) if i.startswith("test:") or (st.node(i) or {})["kind"] in ("method", "function", "test")]
            if not ids:
                ids = [r["id"] for r in st.q("SELECT id FROM nodes WHERE kind='test' AND (id LIKE ? OR name=?)",
                                             (f"%{spec.split('::')[-1]}", spec.split("::")[-1]))]
            if ids:
                n = st.node(ids[0])
                row.update(status="done", at=loc(n["file"], n["line"]) if n else None, why="test exists", tests=[_tid(ids[0])])
                claimed.update(ids)
                test_rows_all.append({"test": ids[0] if ids[0].startswith("test:") else f"test:{spec}", "file": n["file"] if n else None,
                                      "name": n["name"] if n else spec})
            else:
                row.update(status="missing", why="no such test at head")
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
    unplanned = [c for c in changed if c["id"] not in claimed and c["kind"] not in ("class", "interface", "trait", "enum", "test")
                 and not c["id"].startswith("test:")]
    creep = [c for c in unplanned if scope_globs and not _in_scope(c.get("file"), scope_globs)]
    sibs = []
    for it in out_items:
        if it["kind"] != "change":
            continue
        for nid in _resolve(cx, st, it["spec"])[:3]:
            if not nid.startswith("method:"):
                continue
            for s in Q.siblings(st, nid).get("same_method_in_siblings") or []:
                if s["id"] not in changed_ids and s["id"] not in {x["id"] for x in sibs}:
                    sibs.append({"id": s["id"], "of": Q.short_id(nid), "at": loc(s.get("file"), s.get("line"))})
    rows_by_file = {}
    for t in test_rows_all:
        if not t.get("file"):
            continue
        b = rows_by_file.setdefault(t["file"], {"file": t["file"], "cases": []})
        if t.get("test"):
            b["cases"].append({"id": t["test"], "name": t.get("name")})
    php = DI.phpunit_line(root, list(rows_by_file.values())) if phpunit else None
    counts = {s: sum(1 for i in out_items if i["status"] == s) for s in STATUSES}
    ok = counts["missing"] == 0 and counts["violated"] == 0 and not creep
    return {"source": source, "base": base, "graph": (gsha or "")[:8] or None, "freshness": DI.freshness_line(di["freshness"]),
            "overlay": ({"files": len(overlay.get("files") or []), "uncommitted": overlay.get("uncommitted", 0)} if overlay else None),
            "changed_files": sorted(changed_files), "items": out_items, "counts": counts,
            "unplanned": [{"id": c["id"], "name": c["name"], "kind": c["kind"], "at": loc(c["file"], c["line"]),
                           "outside_scope": c in creep} for c in unplanned],
            "scope": scope_globs, "scope_creep": len(creep), "siblings": sibs, "phpunit_command": php, "ok": ok}


# ----------------------------------------------------------------------------------------------- draft

_SYM = re.compile(r"`([^`\n]{2,120})`|\b([A-Z][A-Za-z0-9_]*(?:\\[A-Z][A-Za-z0-9_]*)*(?:::|->|\.)[A-Za-z_][A-Za-z0-9_]*)\b"
                  r"|\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b")
_ROUTE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[\w\-/{}.:]*)")
_COL = re.compile(r"\b([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)\b")


def draft(st: GraphStore, text: str, *, max_siblings: int = 8) -> dict:
    """A proposed cg-plan block from free text: {block, lines: [{kind, spec, why}], unresolved}."""
    from .plans import Ctx
    cx = Ctx(st, {})
    lines, seen, unresolved = [], set(), []

    def add(kind, spec, why):
        key = (kind, spec)
        if key not in seen:
            seen.add(key)
            lines.append({"kind": kind, "spec": spec, "why": why})

    text = text or ""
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
    syms = []
    for m in _SYM.finditer(text):
        tok = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if not tok or tok.startswith(("http", "/", "$ ", "cg ")) or " " in tok and "::" not in tok:
            continue
        syms.append(tok.replace("->", "::").rstrip("()"))
    for m in _COL.finditer(text):
        col = f"column:{m.group(1)}.{m.group(2)}"
        if st.node(col):
            add("writes", f"{m.group(1)}.{m.group(2)}", "mentioned column") if st.q(
                "SELECT 1 FROM edges WHERE dst=? AND kind='WRITES_COLUMN' LIMIT 1", (col,)) else None
    code_ids = []
    for tok in dict.fromkeys(syms):
        col = f"column:{tok}" if "." in tok and tok.islower() else None
        if col and st.node(col):
            add("writes", tok, "mentioned column")
            continue
        ids = [i for i in dict.fromkeys(Q.resolve_targets(st, tok)) if st.node(i)]
        ids = [i for i in ids if (st.node(i) or {})["kind"] in ("method", "function", "class", "constant", "enum_case", "test",
                                                               "composable", "component", "store", "interface", "trait", "enum")]
        if not ids:
            if re.search(r"[A-Z]|::|_", tok):
                unresolved.append(tok)
            continue
        if len(ids) > 3 and "::" not in tok:      # a bare class: its class node, not every method
            ids = [i for i in ids if not i.startswith("method:")] or ids[:3]
        for i in ids[:3]:
            n = st.node(i)
            if n["kind"] == "test" or i.startswith("test:"):
                add("test", _tid(i), "mentioned test")
            else:
                add("change", n["fqn"] or Q.short_id(i), "mentioned")
                code_ids.append(i)
    nsib = 0
    for i in code_ids:
        if not i.startswith("method:"):
            continue
        for s in Q.siblings(st, i).get("same_method_in_siblings") or []:
            if nsib >= max_siblings:
                break
            n = st.node(s["id"])
            if n:
                nsib += 1
                add("change", n["fqn"] or Q.short_id(s["id"]), f"sibling of {Q.short_id(i)} (same method in a sibling class)")
    for t in _tests_for(st, code_ids)[:12]:
        if t.get("test"):
            add("test", _tid(t["test"]), "reaches a mentioned symbol")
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


def render_md(res: dict) -> str:
    out = ["## Plan check", ""]
    if res.get("source"):
        out.append(f"Plan from {res['source'].get('ref')}" + (f" ({res['source']['from']})" if res["source"].get("from") else ""))
    out.append(f"`{res['freshness']}`")
    if res.get("overlay"):
        out.append(f"Overlay: {res['overlay']['files']} changed file(s); overlay includes {res['overlay']['uncommitted']} "
                   "uncommitted/untracked file(s).")
    c = res["counts"]
    out += ["", " · ".join(f"{k} {c[k]}" for k in STATUSES) + f" · scope creep {res['scope_creep']}"
            + (" · **OK**" if res["ok"] else " · **NOT OK**"), "",
            "| # | Item | Status | Where | Tests | Why |", "|---|---|---|---|---|---|"]
    for n, it in enumerate(res["items"], 1):
        out.append(f"| {n} | `{_cell(it['kind'])}: {_cell(it['spec'])}` | {it['status']} | {_cell(it['at'])} | "
                   f"{_cell(', '.join(it['tests']))} | {_cell(it['why'])} |")
    if res["unplanned"]:
        out += ["", "### Unplanned changes", ""]
        out += [f"- `{u['name']}` ({u['kind']}) {u['at']}" + (" **outside scope**" if u["outside_scope"] else "")
                for u in res["unplanned"]]
    if res["siblings"]:
        out += ["", "### Siblings not changed", ""]
        out += [f"- `{Q.short_id(s['id'])}` {s['at']} (sibling of `{s['of']}`)" for s in res["siblings"]]
    if res.get("phpunit_command") and not res["phpunit_command"].startswith("("):
        out += ["", "### Tests to run", "", "```", res["phpunit_command"], "```"]
    return "\n".join(out)


def render_text(res: dict) -> str:
    out = [res["freshness"]]
    if res.get("overlay"):
        out.append(f"overlay includes {res['overlay']['uncommitted']} uncommitted/untracked files")
    for it in res["items"]:
        out.append(f"{it['status']:<9} {it['kind']}: {it['spec']}  {it['at'] or ''}  {it['why']}"
                   + (f"  tests: {', '.join(it['tests'])}" if it["tests"] else ""))
    for u in res["unplanned"]:
        out.append(f"unplanned {u['name']} ({u['kind']}) {u['at']}" + ("  outside scope" if u["outside_scope"] else ""))
    for s in res["siblings"]:
        out.append(f"sibling   {Q.short_id(s['id'])} {s['at']} (of {s['of']}) not changed")
    if res.get("phpunit_command"):
        out.append(res["phpunit_command"])
    c = res["counts"]
    out.append(("ok" if res["ok"] else "NOT OK") + ": " + ", ".join(f"{c[k]} {k}" for k in STATUSES)
               + f", {res['scope_creep']} outside scope")
    return "\n".join(out)


def run(db: str, issue: str | None, pr: str | None = None, *, root=None, base: str | None = None, use_overlay: bool = True,
        draft_mode: bool = False, issue_text: str | None = None, pr_text: str | None = None, quiet: bool = False,
        warn=None) -> dict:
    """Shared by the CLI and MCP: {"mode": "draft", ...draft} or {"mode": "verify", ...report}. Raises VerifyError."""
    from .overlay import OverlayError, build, default_root
    if not os.path.isfile(db) or os.path.getsize(db) == 0:
        raise VerifyError(f"no graph at {db}: run `cg index` first")
    main_st = GraphStore(db)
    root = str(root or default_root((main_st.meta() or {}).get("root")))
    src = {"title": "", "body": issue_text, "ref": "issue text"} if issue_text is not None else read_source(issue, "issue", root)
    prs = {"title": "", "body": pr_text, "ref": "PR text"} if pr_text is not None else read_source(pr, "pr", root)
    if src is None and prs is None:
        raise VerifyError("give --issue (a number, a URL or a file) or --pr")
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
                 source={"ref": origin[0]["ref"], "from": origin[1]})
    return {"mode": "verify", **res}
