"""`cg diff-impact`: the review scope of a git diff, read from a prebuilt graph.

The changed line ranges of `git diff base..head` (or base against the working tree) are mapped to the
symbols of the graph DB, so the head does not need its own index. For each changed symbol it lists the
callers and callees (1 hop, 2 with `--depth 2` or for `.cg.yaml` `diff_impact.deep_paths`), the test
files that reach it, and, with a linked DB, the client call sites of a changed route handler. The first
line says whether the graph matches the diff (`graph <sha> head <sha> ok`) or how far behind it is.
"""
from __future__ import annotations

import fnmatch
import json
import re
from collections import defaultdict
from pathlib import Path

from . import query as Q
from .affected import _diff_path, _git, _parse_name_status, _plural, _via_of
from .core.model import CONFIDENCE_RANK, EDGE_KINDS

_HUNK2 = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# caller -> callee edges: every propagating kind plus constructor use; structure (CONTAINS, EXTENDS) and test edges stay out
FLOW_KINDS = tuple(sorted({k for k, (prop, _) in EDGE_KINDS.items() if prop} | {"INSTANTIATES"}))
SKIP_KINDS = ("module", "file")
# a declaration on an added line: def / function / fn / func / class / interface / trait / const x = (...) =>
_DECL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:(?:public|private|protected|static|abstract|final|async|override|readonly|"
    r"open|internal|suspend|inline|pub(?:\([^)]*\))?)\s+)*"
    r"(?:def|function|fn|func|fun|class|interface|trait|enum|struct|"
    r"(?:const|let|var)\s+(?=[A-Za-z_$][\w$]*\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)))"
    r"\s*&?\s*([A-Za-z_$][\w$]*)")
SECTIONS = ("changed", "callers", "callees", "tests", "clients")


# ----------------------------------------------------------------------------------------------- git

def rev_sha(root, rev: str) -> str:
    """Full commit SHA of `rev`; ValueError when it is not a commit (or `root` is not a checkout)."""
    try:
        sha = _git(root, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"]).strip()
    except ValueError as ex:
        msg = str(ex)
        if "not a git repository" in msg.lower():
            raise ValueError(f"{root} is not a git checkout") from None
        sha = ""
    if not sha:
        raise ValueError(f"unknown git revision {rev!r}")
    return sha


_sha = rev_sha


def _hunks_both(diff: str) -> dict[str, dict]:
    """Per new-side path: old / new inclusive ranges, the added lines `(new line, text)`, and the gaps
    (`old_gap` / `new_gap`): a pure insertion or deletion leaves no line on one side, only the point after line N."""
    found: dict[str, dict] = defaultdict(lambda: {"old": [], "new": [], "added": [], "old_gap": [], "new_gap": []})
    current, new_no = None, 0
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            current = None
        elif line.startswith("rename to "):
            current = line[len("rename to "):]
        elif line.startswith("+++ "):
            path = _diff_path(line[4:])
            current = None if path == "/dev/null" else (path[2:] if path.startswith("b/") else path)
        elif line.startswith("--- ") and current is None:
            continue
        elif line.startswith("@@"):
            m = _HUNK2.match(line)
            if not m or not current:
                continue
            o0, oc = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1
            n0, nc = int(m.group(3)), int(m.group(4)) if m.group(4) is not None else 1
            h = found[current]
            if oc == 0:
                h["old_gap"].append(o0)
            else:
                h["old"].append((o0, o0 + oc - 1))
            if nc == 0:
                h["new_gap"].append(n0)
            else:
                h["new"].append((n0, n0 + nc - 1))
            new_no = n0
        elif current and line.startswith("+") and not line.startswith("+++"):
            found[current]["added"].append((new_no, line[1:]))
            new_no += 1
    return found


def _without_blank(ranges: list, added: list) -> list:
    """New-side ranges without whitespace-only added lines (a blank line between two methods changes neither, and
    not the class around them). A range of only blank lines is dropped."""
    blank = {n for n, text in added if not text.strip()}
    if not blank:
        return ranges
    out = []
    for a, b in ranges:
        run = None
        for n in range(a, b + 1):
            if n in blank:
                if run:
                    out.append(run)
                    run = None
            else:
                run = (run[0], n) if run else (n, n)
        if run:
            out.append(run)
    return out


def diff_changes(root, base: str, head: str | None) -> list[dict]:
    """Changed files of base..head (head None: base against the working tree and index, untracked files added).
    Each entry: path, status (A/M/D/R), old_path, old / new ranges, added lines."""
    revs = [base, head] if head else [base]
    listed = _parse_name_status(_git(root, ["diff", "--relative", "--no-color", "-M", "-z", "--name-status", *revs, "--"]))
    hunks = _hunks_both(_git(root, ["diff", "--relative", "--no-color", "--no-ext-diff", "--no-textconv",
                                    "--src-prefix=a/", "--dst-prefix=b/", "-M", "-U0", *revs, "--"]))
    out = []
    for ch in listed:
        st = ch["status"] if ch["status"] in ("A", "D", "R") else "M"
        h = hunks.get(ch["path"]) or {"old": [], "new": [], "added": [], "old_gap": [], "new_gap": []}
        h = {**h, "new": _without_blank(h["new"], h["added"])}
        out.append({"path": ch["path"], "status": st, "old_path": ch["old_path"] if st == "R" else None, **h})
    if head is None:
        seen = {c["path"] for c in out}
        for path in _git(root, ["ls-files", "-o", "--exclude-standard", "-z"]).split("\0"):
            if path and path not in seen:
                try:
                    text = (Path(root) / path).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
                out.append({"path": path, "status": "A", "old_path": None, "old": [], "new": [], "old_gap": [],
                            "new_gap": [], "added": list(enumerate(text.splitlines(), 1))})
    return out


def changed_since(root, graph_sha: str, base_sha: str) -> list[str]:
    return [p for p in _git(root, ["diff", "--relative", "--name-only", "-z", graph_sha, base_sha, "--"]).split("\0") if p]


def _is_ancestor(root, a: str, b: str) -> bool:
    try:
        _git(root, ["merge-base", "--is-ancestor", a, b])
        return True
    except ValueError:
        return False


from .fresh import graph_commit  # noqa: E402  (re-exported: diff_impact.graph_commit)


def freshness(root, graph_sha: str | None, base_sha: str, head_sha: str) -> dict:
    out = {"graph": graph_sha, "head": head_sha, "base": base_sha, "status": "unknown", "changed_files": 0, "files": []}
    if not graph_sha:
        return out
    try:
        graph_full = rev_sha(root, graph_sha)
    except ValueError:
        out["status"] = "missing"         # the graph's commit is not in this checkout (shallow clone, other repo)
        return out
    out["graph"] = graph_full
    if graph_full in (head_sha, base_sha):
        out["status"] = "ok"
        return out
    # the reviewed change itself is not drift: a graph at base is ok. Drift is what changed between the graph's
    # commit and the base (main moved on after the graph was built, or the graph is newer than the base).
    files = changed_since(root, graph_full, base_sha)
    out["files"], out["changed_files"] = files, len(files)
    if not files:
        out["status"] = "ok"
    elif _is_ancestor(root, base_sha, graph_full) and _is_ancestor(root, graph_full, head_sha):
        out["status"] = "between"
    elif _is_ancestor(root, base_sha, graph_full):
        out["status"] = "ahead"
    else:
        out["status"] = "behind"
    return out


def freshness_line(fr: dict) -> str:
    g = (fr.get("graph") or "")[:8] or "unknown"
    h = (fr.get("head") or "")[:8]
    s = fr["status"]
    if fr.get("overlay"):
        return (f"graph {g} head {h} ok: overlay re-indexed {_plural(fr['overlay']['files'], 'changed file')} "
                "at head (all results current)")
    if s == "ok":
        return f"graph {g} head {h} ok"
    if s == "behind":
        return (f"graph {g} head {h} behind: {_plural(fr['changed_files'], 'file')} changed since graph "
                "(marked stale; all other results current)")
    if s == "between":
        return f"graph {g} head {h} between base and head: {_plural(fr['changed_files'], 'changed file')} since base"
    if s == "ahead":
        return f"graph {g} head {h} ahead: {_plural(fr['changed_files'], 'changed file')} between base and graph"
    if s == "missing":
        return f"graph {g} head {h} unknown: the graph commit is not in this checkout"
    return f"graph unknown head {h}"


# ----------------------------------------------------------------------------------------------- symbols

def _rows(st, ids) -> dict[str, dict]:
    info: dict[str, dict] = {}
    ids = list(ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = ",".join("?" * len(chunk))
        for r in st.q(f"SELECT id, kind, name, fqn, file, line, end_line, entry_kind, attrs FROM nodes WHERE id IN ({q})", chunk):
            info[r["id"]] = dict(r)
    return info


def _names_in_file(st, path: str) -> set[str]:
    rows = st.q("SELECT name FROM nodes WHERE file=?", (path,))
    if not rows and "/" in path:
        rows = st.q("SELECT name FROM nodes WHERE file LIKE ? ESCAPE '\\'", ("%/" + Q._like(path),))
    return {r["name"] for r in rows}


def _short_name(name: str | None) -> str:
    return re.split(r"[.:\\#]", name or "")[-1] if name else ""


def _member_prefix(st, root, overlay) -> str:
    """A linked graph stores files as `<member>/<path>`: the prefix of the member whose checkout is diffed."""
    meta = st.meta() or {}
    if not meta.get("repos"):
        return ""
    member = (overlay or {}).get("member")
    if not member:
        try:
            from .overlay import OverlayError, pick_member
            member = pick_member(meta, Path(root).resolve())
        except Exception:  # noqa: BLE001 - not a member checkout: paths as they are
            return ""
    return f"{member}/"


def map_changes(st, changes: list[dict], side: str) -> tuple[list[str], list[dict], list[str]]:
    """Changed symbol ids, new symbols not in the graph (`file`, `line`, `name`), and changed files with no symbol."""
    ids, new, empty, seen = [], [], [], set()
    for ch in changes:
        path, status = ch["path"], ch["status"]
        if status == "D":
            got = Q.file_symbols(st, path, None)
        elif status == "A":
            got = Q.file_symbols(st, path, None)
        elif side == "old":
            got = _at(st, ch.get("old_path") or path, ch["old"], ch["old_gap"], status == "R")
        else:
            got = _at(st, path, ch["new"], ch["new_gap"], status == "R")
            if not got and ch.get("old_path"):
                got = _at(st, ch["old_path"], ch["old"], ch["old_gap"], True)
        got = [i for i in got if i not in seen]
        seen.update(got)
        ids += got
        if status != "D":
            known = _names_in_file(st, path) | (_names_in_file(st, ch["old_path"]) if ch.get("old_path") else set())
            short = {_short_name(n) for n in known}
            fresh = []
            for line_no, text in ch.get("added") or []:
                m = _DECL.match(text)
                if m and m.group(1) not in known and m.group(1) not in short:
                    fresh.append({"file": path, "line": line_no, "name": m.group(1)})
            if status == "A" and not got and not fresh:
                fresh.append({"file": path, "line": None, "name": None})
            new += fresh
        if not got and status != "A":
            empty.append(path)
    return ids, new, empty


def _at(st, path: str, ranges: list, gaps: list, whole: bool = False) -> list[str]:
    """Symbols on the changed lines, plus those around a gap (an insertion / deletion point after line N that
    lies inside the symbol: lines N and N+1 both belong to it). `whole`: a rename with no hunks is the whole file."""
    if not ranges and not gaps:
        return Q.file_symbols(st, path, None) if whole else []
    ids = Q.file_symbols(st, path, ranges) if ranges else []
    for n in gaps:
        if n < 1:
            continue
        after = set(Q.file_symbols(st, path, [(n + 1, n + 1)]))
        ids += [i for i in Q.file_symbols(st, path, [(n, n)]) if i in after and i not in ids]
    return ids


def _deep_match(node: dict, patterns: list[str]) -> bool:
    f, name, fqn = node.get("file") or "", node.get("name") or "", node.get("fqn") or ""
    for p in patterns:
        if any(c in p for c in "*?["):
            if fnmatch.fnmatch(f, p) or fnmatch.fnmatch(fqn, p) or fnmatch.fnmatch(name, p):
                return True
        elif p.lower() in f.lower() or p.lower() in fqn.lower() or p.lower() in name.lower():
            return True
    return False


# ----------------------------------------------------------------------------------------------- walks

def _walk(st, seed: str, depth: int, direction: str, min_rank: int, test_ids: set) -> list[dict]:
    """Breadth-first over FLOW_KINDS edges. direction `in`: callers (row at the call site); `out`: callees (row at the
    callee's definition, or the use site when the callee has no file, e.g. a table or an env key)."""
    kinds = ",".join("?" * len(FLOW_KINDS))
    near, far = ("dst", "src") if direction == "in" else ("src", "dst")
    seen, frontier, out = {seed}, [seed], []
    for hop in range(1, depth + 1):
        nxt = []
        for nid in frontier:
            rows = st.q(f"SELECT {far} AS other, kind, file, line, confidence FROM edges WHERE {near}=? AND kind IN ({kinds}) "
                        "AND conf_rank>=? ORDER BY file, line", (nid, *FLOW_KINDS, min_rank))
            for r in rows:
                other = r["other"]
                if other in seen or other in test_ids:
                    continue
                seen.add(other)
                nxt.append(other)
                out.append({"id": other, "hop": hop, "via": seed if hop == 1 else nid, "edge": r["kind"],
                            "confidence": r["confidence"], "site_file": r["file"], "site_line": r["line"]})
        frontier = nxt
        if not frontier:
            break
    return out


def _client_calls(cst, handler: str, route_ids: list[str]) -> list[dict]:
    """Client call sites in a linked DB: client code -HTTP_CALLS-> endpoint -MATCHES_ROUTE-> route -ROUTES_TO-> handler."""
    def ids_for(nid):
        return [r["id"] for r in cst.q("SELECT id FROM nodes WHERE id=? OR id LIKE ? ESCAPE '\\'", (nid, "%:" + Q._like(nid)))]
    routes = set()
    for h in ids_for(handler):
        routes.update(r["src"] for r in cst.q("SELECT src FROM edges WHERE dst=? AND kind='ROUTES_TO'", (h,)))
    for rid in route_ids:
        routes.update(ids_for(rid))
    out, seen = [], set()
    for rid in sorted(routes):
        for m in cst.q("SELECT src FROM edges WHERE dst=? AND kind='MATCHES_ROUTE'", (rid,)):
            ep = cst.node(m["src"])
            for c in cst.q("SELECT src, file, line FROM edges WHERE dst=? AND kind='HTTP_CALLS' ORDER BY file, line", (m["src"],)):
                key = (c["src"], c["file"], c["line"])
                if key in seen:
                    continue
                seen.add(key)
                cn = cst.node(c["src"])
                out.append({"id": c["src"], "name": cn["name"] if cn else Q.short_id(c["src"]), "kind": cn["kind"] if cn else "?",
                            "file": c["file"], "line": c["line"], "route": rid,
                            "endpoint": ep["name"] if ep else Q.short_id(m["src"]), "via": handler})
    return out


# ----------------------------------------------------------------------------------------------- main

def diff_impact(st, db: str, root, base: str, head: str | None = None, *, depth: int = 1, limit: int = 50,
                deep_paths: list[str] | None = None, tests: bool = True, clients=None,
                min_conf: str = "heuristic", near_depth: int | None = 3, phpunit: bool = False,
                overlay: dict | None = None, main_st=None, siblings: bool = False,
                siblings_limit: int | None = None, duplicates: bool = True, mark_since: bool = True,
                new_only: bool = False) -> dict:
    """Review scope of base..head. Raises ValueError for a bad revision or a root that is not a checkout.
    `overlay`: the info of overlay.build(); `st` is then the overlay DB and `main_st` the main graph."""
    base_sha = _sha(root, base)
    head_sha = _sha(root, head) if head else _sha(root, "HEAD")
    changes = diff_changes(root, base, head)
    fr = freshness(root, graph_commit(st, db, root), base_sha, head_sha)
    # the graph's line numbers are the new side when it was built at the head, else the old side (built at base / main)
    # line numbers come from the new side when the graph is at the head, or when it was built on top of the base
    # (it holds the head's content, or the range's own changes); otherwise from the old side (graph at base / main)
    newest_side = (overlay is not None or fr.get("graph") == head_sha
                   or fr["status"] in ("unknown", "missing", "between", "ahead"))
    if overlay is not None:
        fr["overlay"] = {"files": len(overlay.get("files") or []), "context": overlay.get("context", 0),
                         "seconds": overlay.get("seconds"), "cached": bool(overlay.get("cached"))}
    side = "new" if newest_side else "old"
    prefix = _member_prefix(st, root, overlay)
    ids, new, empty = map_changes(st, [dict(ch, path=prefix + ch["path"],
                                            **({"old_path": prefix + ch["old_path"]} if ch.get("old_path") else {}))
                                       for ch in changes] if prefix else changes, side)
    info = _rows(st, ids)
    stale = set() if overlay is not None else set(fr.get("files") or [])
    hit_stale = _hit_stale(root, fr, head, overlay)
    main_ids = None
    if overlay is not None and main_st is not None:
        main_ids = {r["id"] for r in _q_ids(main_st, ids)}
    deep_paths = list(deep_paths or [])
    changed = []
    for nid in ids:
        n = info.get(nid)
        if not n or n["kind"] in SKIP_KINDS:
            continue
        deep = bool(deep_paths) and _deep_match(n, deep_paths)
        changed.append({"id": nid, "name": n["name"], "kind": n["kind"], "file": n["file"], "line": n["line"],
                        "depth": max(depth, 2) if deep else depth, "deep": deep,
                        **({"stale": True} if n["file"] in stale else {}),
                        **({"new_in_pr": True} if main_ids is not None and nid not in main_ids else {})})
    changed.sort(key=lambda c: (c["file"] or "", c["line"] or 0, c["id"]))
    changed_ids = {c["id"] for c in changed}
    min_rank = CONFIDENCE_RANK.get(min_conf, 0)
    # test code is listed under tests, not as a caller
    all_tests = {r["id"] for r in st.q("SELECT id FROM nodes WHERE kind='test' OR entry_kind='test'")}
    callers, callees, seen_in, seen_out = [], [], set(changed_ids), set(changed_ids)
    for c in changed:
        if c["id"] in all_tests:
            continue
        for row in _walk(st, c["id"], c["depth"], "in", min_rank, all_tests):
            if row["id"] not in seen_in:
                seen_in.add(row["id"])
                callers.append(row)
        for row in _walk(st, c["id"], c["depth"], "out", min_rank, all_tests):
            if row["id"] not in seen_out:
                seen_out.add(row["id"])
                callees.append(row)
    meta = _rows(st, [r["id"] for r in callers + callees])
    for row, where in [(r, "site") for r in callers] + [(r, "def") for r in callees]:
        n = meta.get(row["id"]) or {}
        row["name"], row["kind"] = n.get("name") or Q.short_id(row["id"]), n.get("kind") or "?"
        if where == "site" and row.get("edge") in ("READS_CONST", "USES_VALUE") and str(row["via"]).startswith(Q.CONST_TARGET):
            row["reads_const"] = True       # the seed is a constant / enum case and this caller reads it
        if where == "def" and n.get("file"):
            row["file"], row["line"] = n["file"], n.get("line")
        else:
            row["file"], row["line"] = row["site_file"] or n.get("file"), row["site_line"] or n.get("line")
        row["via"] = Q.short_id(row["via"])
    for rows in (callers, callees):
        rows.sort(key=lambda r: (r["hop"], r.get("file") or "", r.get("line") or 0, r["id"]))
    test_rows = []
    if tests or phpunit:
        seeds = [c["id"] for c in changed if c["id"] not in all_tests]
        by_file: dict[str, dict] = {}
        if seeds:
            cov = Q.tests_covering(st, "", targets=seeds, min_conf=min_conf, near_depth=near_depth)
            for key in ("direct", "transitive", "ui"):
                for t in cov.get(key) or []:
                    f = t.get("file")
                    if not f:
                        continue
                    if f in by_file:
                        by_file[f]["tests"] += 1
                    else:
                        by_file[f] = {"file": f, "line": t.get("line"), "name": t.get("name"), "kind": f"{key} test",
                                      "via": _via_of(t), "tests": 1, "cases": [], "_ids": []}
                    if t.get("test") not in by_file[f]["_ids"]:
                        by_file[f]["_ids"].append(t.get("test"))
                        by_file[f]["cases"].append({"id": t.get("test"), "name": t.get("name")})
        for c in changed:          # a changed test file is in scope too
            if c["id"] in all_tests and c["file"] and c["file"] not in by_file:
                by_file[c["file"]] = {"file": c["file"], "line": c["line"], "name": c["name"], "kind": "changed test",
                                      "via": Q.short_id(c["id"]), "tests": 1, "cases": [], "_ids": []}
            if c["id"] in all_tests and by_file.get(c["file"]) is not None and c["id"] not in by_file[c["file"]]["_ids"]:
                by_file[c["file"]]["_ids"].append(c["id"])
                by_file[c["file"]]["cases"].append({"id": c["id"], "name": c["name"]})
        test_rows = sorted(by_file.values(), key=lambda t: (t["file"], t["line"] or 0))
    client_rows: list[dict] | None = None
    if clients is not None:
        client_rows, seen_c = [], set()
        for c in changed:
            route_ids = [c["id"]] if c["kind"] == "route" else []
            for row in _client_calls(clients, c["id"], route_ids):
                key = (row["id"], row["file"], row["line"])
                if key not in seen_c:
                    seen_c.add(key)
                    row["via"] = Q.short_id(row["via"])
                    client_rows.append(row)
    phpunit_command = phpunit_line(root, test_rows) if phpunit else None
    for t in test_rows:
        t.pop("_ids", None)
    if not tests:
        test_rows = []
    sections = {"changed": changed + [{"file": n["file"], "line": n["line"], "name": n["name"], "kind": "new, not in graph",
                                       "new": True} for n in new],
                "callers": callers, "callees": callees, "tests": test_rows, "clients": client_rows or []}
    sib_rows = siblings_not_changed(st, changed, hit_stale) if siblings else None
    dup_rows = None
    if duplicates and main_ids is not None:        # new symbols come from the overlay
        from . import reuse as R
        new_ids = [c["id"] for c in changed if c.get("new_in_pr") and c["kind"] in R.KINDS]
        try:
            dup_rows = R.duplicates(st, new_ids, root=root) if new_ids else []
        except Exception:      # noqa: BLE001 - a duplicate hint must never break the review scope
            dup_rows = []
    if hit_stale:
        for k in ("callers", "callees", "tests", "clients"):
            for r in sections[k]:
                if r.get("file") in hit_stale:
                    r["stale"] = True
    shown, truncated = _cap(sections, limit)
    out = {"base": base, "head": head, "base_sha": base_sha, "head_sha": head_sha, "freshness": fr, "side": side,
           "depth": depth, "deep_paths": deep_paths, "limit": limit,
           "files": [{"path": c["path"], "status": c["status"], **({"old_path": c["old_path"]} if c.get("old_path") else {})}
                     for c in changes],
           "not_indexed": empty, "counts": {k: len(v) for k, v in sections.items()}, "truncated": truncated,
           "tests_skipped": not tests, "clients_db": clients is not None,
           **({"phpunit_command": phpunit_command} if phpunit else {})}
    for k in SECTIONS:
        out[k] = [{kk: vv for kk, vv in r.items() if kk not in ("site_file", "site_line")} for r in shown[k]]
    if dup_rows is not None:
        out["duplicates"] = dup_rows
    if sib_rows is not None:
        out["siblings"], out["siblings_more"] = cap_siblings(sib_rows, SIB_LIMIT if siblings_limit is None else siblings_limit)
        out["counts"]["siblings"] = len(sib_rows)
    try:
        st_rows = setting_changes(st, changes, prefix)
    except Exception:      # noqa: BLE001 - settings must never break the review scope
        st_rows = []
    if st_rows:
        out["settings"] = st_rows
    if mark_since or new_only:
        from .prbase import mark_diff_impact
        try:
            mark_diff_impact(out, st, root, base, head, prefix, new_only)
        except Exception:      # noqa: BLE001 - the marks must never break the review scope
            pass
    return out


SIB_DISPATCH = ("OVERRIDDEN_BY", "IMPLEMENTED_BY")
# reason strength, highest first in the list
RANK = {"override": 5, "same_method": 4, "class": 3, "writes": 3, "column": 2, "table": 1}
SIB_LIMIT = 10
BUSY_TABLE = 15      # a table more methods access than this is no sibling signal (its columns still are)
BUSY_PARENT = 15     # a base class / interface / trait with more children than this makes no sibling classes
BUSY_COLUMN = 15     # a column more methods read than this is no sibling signal (writing it still is, if few write)
SIB_HIER = ("EXTENDS", "IMPLEMENTS", "USES_TRAIT")


def _busy_parent(st, parent: str, cache: dict) -> bool:
    """Too common to mean anything: a vendor / framework base (not in the project), or one with many children."""
    if parent not in cache:
        if parent.startswith("external_"):
            cache[parent] = True
        else:
            n = st.q("SELECT COUNT(DISTINCT src) AS n FROM edges WHERE dst=? AND kind IN (?,?,?)", (parent, *SIB_HIER))
            cache[parent] = bool(n) and n[0]["n"] > BUSY_PARENT
    return cache[parent]
SIB_CALLABLE = ("method", "function")
SIB_TABLE_KINDS = ("READS_COLUMN", "WRITES_COLUMN", "MENTIONS_COLUMN", "READS_TABLE", "WRITES_TABLE")


def _short_res(rid: str) -> str:
    kind, _, rest = rid.partition(":")
    return f"{kind} {rest}"


def siblings_not_changed(st, changed: list[dict], hit_stale: set | None = None) -> list[dict]:
    """For each changed symbol, sibling code paths the diff did not change, from `cg siblings`:
    - same-named methods in sibling classes (same parent class / interface / trait);
    - overrides: other implementations of a method it overrides or implements, and its own overrides;
    - parallel classes: methods that access the same table / column.
    One row per sibling, with every changed symbol it is a sibling of and a why."""
    changed_ids = {c["id"] for c in changed}
    found: dict[str, dict] = {}
    busy_parents: dict[str, bool] = {}

    def add(sid: str, of: str, why: str, rank: int = 0):
        if sid in changed_ids or sid == of:
            return
        row = found.setdefault(sid, {"id": sid, "of": [], "why": [], "rank": 0})
        row["rank"] = max(row["rank"], rank)
        o = Q.short_id(of)
        if o not in row["of"]:
            row["of"].append(o)
        if why not in row["why"]:
            row["why"].append(why)

    for c in changed:
        cid = c["id"]
        if c["kind"] in ("test",) or cid.startswith("test:"):
            continue
        sib = Q.siblings(st, cid, limit=10**9)
        if not sib["targets"] or sib["targets"][0] != cid:
            continue
        # hierarchy: sibling classes share a parent; for a method, the same-named method in those classes
        parents = {}
        for h in sib["hierarchy"]:
            if not _busy_parent(st, h["parent"], busy_parents):
                parents.setdefault(h["sibling"], (h["kind"], h["parent"]))
        if c["kind"] in Q.CLASS_KINDS:
            for sc, (k, p) in parents.items():
                # a shared trait is a mixin, not a family: weaker than a shared base
                add(sc, cid, f"sibling class: both {k.lower()} {Q.short_id(p)}",
                    RANK["column"] if k == "USES_TRAIT" else RANK["class"])
        for m in sib["same_method_in_siblings"]:
            owner = [p for sc, (k, p) in parents.items()
                     if m["id"].startswith(f"method:{sc.split(':', 1)[1]}::")]
            if not owner:       # only through a base too common to mean anything
                continue
            via = f" (sibling class through {Q.short_id(owner[0])})"
            trait_only = all(k == "USES_TRAIT" for sc, (k, p) in parents.items() if p in owner)
            add(m["id"], cid, f"same method in a sibling class{via}", RANK["column"] if trait_only else RANK["same_method"])
        if c["kind"] in SIB_CALLABLE:
            dq = ",".join("?" * len(SIB_DISPATCH))
            # the methods this one overrides / implements, and their other implementations
            for r in st.q(f"SELECT src AS parent FROM edges WHERE dst=? AND kind IN ({dq})", (cid, *SIB_DISPATCH)):
                p = r["parent"]
                for o in st.q(f"SELECT dst FROM edges WHERE src=? AND kind IN ({dq})", (p, *SIB_DISPATCH)):
                    add(o["dst"], cid, f"other implementation of {Q.short_id(p)}", RANK["override"])
            # overrides / implementations of the changed method itself
            for r in st.q(f"SELECT dst, kind FROM edges WHERE src=? AND kind IN ({dq})", (cid, *SIB_DISPATCH)):
                word = "override" if r["kind"] == "OVERRIDDEN_BY" else "implementation"
                add(r["dst"], cid, f"{word} of the changed {Q.short_id(cid)}", RANK["override"])
            # parallel classes: other methods accessing the same table / column
            kq = ",".join("?" * len(SIB_TABLE_KINDS))
            mine: dict[str, set] = defaultdict(set)
            for x in st.q(f"SELECT DISTINCT dst, kind FROM edges WHERE src=? AND kind IN ({kq})", (cid, *SIB_TABLE_KINDS)):
                mine[x["dst"]].add(x["kind"])
            # a table many methods access says nothing about a sibling: only its columns count then
            busy = set()
            for t in [d for d in mine if d.startswith("table:")]:
                n = st.q(f"SELECT COUNT(DISTINCT src) AS n FROM edges WHERE dst=? AND kind IN ({kq})", (t, *SIB_TABLE_KINDS))
                if n and n[0]["n"] > BUSY_TABLE:
                    busy.add(t)
            # a column many methods read (ids, timestamps) only counts when both write it and few do
            write_only = set()
            for col in [d for d in mine if d.startswith("column:")]:
                n = st.q(f"SELECT COUNT(DISTINCT src) AS n FROM edges WHERE dst=? AND kind IN ({kq})", (col, *SIB_TABLE_KINDS))
                if n and n[0]["n"] > BUSY_COLUMN:
                    w = st.q("SELECT COUNT(DISTINCT src) AS n FROM edges WHERE dst=? AND kind='WRITES_COLUMN'", (col,))
                    if "WRITES_COLUMN" in mine[col] and w and w[0]["n"] <= BUSY_COLUMN:
                        write_only.add(col)
                    else:
                        busy.add(col)
            keys = [d for d in mine if d not in busy]
            if keys:
                q = ",".join("?" * len(keys))
                agg: dict[str, dict] = defaultdict(dict)
                for x in st.q(f"SELECT src, dst, kind FROM edges WHERE dst IN ({q}) AND kind IN ({kq}) AND src != ?",
                              (*keys, *SIB_TABLE_KINDS, cid)):
                    agg[x["src"]].setdefault(x["dst"], set()).add(x["kind"])
                for other, shared in agg.items():
                    if not other.startswith(("method:", "function:")):
                        continue
                    for col in write_only & set(shared):
                        if "WRITES_COLUMN" not in shared[col]:
                            del shared[col]
                    if not shared:
                        continue
                    cols = sorted(d for d in shared if d.startswith("column:"))
                    tabs = sorted(d for d in shared if d.startswith("table:"))
                    both_write = [c for c in cols if "WRITES_COLUMN" in shared[c] and "WRITES_COLUMN" in mine[c]]
                    if both_write:
                        add(other, cid, "parallel code: writes the same " + ", ".join(_short_res(c) for c in both_write),
                            RANK["writes"])
                        continue
                    if cols:
                        add(other, cid, "parallel code: accesses the same " + ", ".join(_short_res(c) for c in cols),
                            RANK["column"])
                        continue
                    add(other, cid, "parallel code: accesses the same " + ", ".join(_short_res(t) for t in tabs), RANK["table"])
    rows = _rows(st, list(found))
    out = []
    for sid, row in found.items():
        n = rows.get(sid)
        if not n or n["kind"] in ("test",):
            continue
        why = row["why"]
        if any(w.startswith("same method in a sibling class") for w in why):
            why = [w for w in why if not w.startswith("other implementation of ")]
        out.append({"id": sid, "name": Q.short_id(sid), "kind": n["kind"], "file": n.get("file"), "line": n.get("line"),
                    "of": row["of"], "why": why, "rank": row["rank"],
                    **({"stale": True} if hit_stale and n.get("file") in hit_stale else {})})
    out.sort(key=lambda r: (-r["rank"], -len(r["of"]), r["file"] or "", r["line"] or 0, r["id"]))
    return out


def sib_count(shown: int, total: int) -> str:
    """`10 of 42` when capped, else `42`."""
    return f"{shown} of {total}" if total > shown else str(total)


def cap_siblings(rows: list[dict], limit: int | None) -> tuple[list[dict], int]:
    """The strongest `limit` rows (already ranked) and how many were left out; limit 0 or None: all."""
    if not limit or limit <= 0 or len(rows) <= limit:
        return rows, 0
    return rows[:limit], len(rows) - limit


PHPUNIT_FILTER_MAX = 2000
NO_PHP_TESTS = "(no PHP tests affected)"


def _php_regex(name: str) -> str:
    """A PHP class / method name as regex text: backslashes doubled, any other metacharacter escaped."""
    return re.sub(r"([\\.^$|?*+()\[\]{}/])", r"\\\1", name)


def phpunit_line(root, test_rows: list[dict]) -> str:
    """One ready-to-run command for the affected PHP tests: `php artisan test` when the root has an `artisan` file,
    else `vendor/bin/phpunit`, with one `--filter` regex OR-joining `Class::method` (or `Class::` when only the
    file is known). A filter longer than PHPUNIT_FILTER_MAX falls back to the test files."""
    runner = "php artisan test" if (Path(root) / "artisan").is_file() else "vendor/bin/phpunit"
    php = [t for t in test_rows if (t.get("file") or "").endswith(".php")]
    if not php:
        return NO_PHP_TESTS
    alts: list[str] = []
    for t in php:
        cases = [c for c in t.get("cases") or [] if (c.get("id") or "").startswith("test:") and "::" in c["id"]]
        if cases:
            for c in cases:
                cls, _, meth = c["id"][len("test:"):].rpartition("::")
                alts.append("^" + _php_regex(cls) + "::" + _php_regex(meth) + "\\b")
        else:
            cls = Path(t["file"]).stem
            alts.append("(^|\\\\)" + _php_regex(cls) + "::")
    alts = list(dict.fromkeys(alts))
    rx = alts[0] if len(alts) == 1 else "(" + "|".join(alts) + ")"
    if len(rx) <= PHPUNIT_FILTER_MAX:
        return f"{runner} --filter '{rx}'"
    files = sorted({t["file"] for t in php})
    return f"{runner} " + " ".join(files)


def _q_ids(st, ids):
    out = []
    ids = list(ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        out += st.q(f"SELECT id FROM nodes WHERE id IN ({','.join('?' * len(chunk))})", chunk)
    return out


def _hit_stale(root, fr: dict, head: str | None, overlay: dict | None) -> set:
    """Files whose hits are marked stale: changed between the graph's commit and the head (the working tree when no
    head is given), minus what the overlay re-indexed. Empty when the graph's commit is unknown."""
    g = fr.get("graph")
    if not g or fr["status"] in ("unknown", "missing") or g == fr.get("head") and head:
        return set()
    try:
        from .overlay import OverlayError, changed_files
        files = set(changed_files(root, g, head))
    except Exception:          # noqa: BLE001 - no marks rather than an error
        return set()
    return files - set((overlay or {}).get("files") or [])


def _cap(sections: dict[str, list], limit: int) -> tuple[dict, dict]:
    """At most `limit` rows in total (0: no cap). Changed symbols first, then a fair share of what is left for each
    other section, so a long caller list does not hide the tests."""
    if not limit or limit <= 0:
        return dict(sections), {k: 0 for k in sections}
    shown = {k: [] for k in sections}
    budget = limit
    first = sections["changed"][:budget]
    shown["changed"], budget = first, budget - len(first)
    rest = [k for k in SECTIONS[1:] if sections[k]]
    alloc = {k: 0 for k in rest}
    while budget > 0:
        open_ = [k for k in rest if alloc[k] < len(sections[k])]
        if not open_:
            break
        for k in open_:
            if budget <= 0:
                break
            alloc[k] += 1
            budget -= 1
    for k in rest:
        shown[k] = sections[k][:alloc[k]]
    return shown, {k: len(sections[k]) - len(shown[k]) for k in sections}


def _loc(r: dict) -> str:
    f = r.get("file") or "?"
    return f"{f}:{r['line']}" if r.get("line") else f


def _st_tail(r: dict) -> str:
    from .prbase import since_tail
    return ("  stale: re-read" if r.get("stale") else "") + (since_tail(r) if r.get("since") == "already on base" else "")


def render(res: dict) -> str:
    out = [freshness_line(res["freshness"])]
    from .prbase import header as _since_header
    if _since_header(res):
        out.append(_since_header(res))
    fr = res["freshness"]
    if fr.get("files") and fr["status"] in ("behind", "ahead"):
        files = fr["files"]
        out.append(f"graph drift ({_plural(len(files), 'file')} differ between graph and base; their line numbers may be off)")
        out += [f"  {p}" for p in files[:10]]
        if len(files) > 10:
            out.append(f"  … {len(files) - 10} more")
    labels = {"changed": "changed symbols", "callers": "callers", "callees": "callees", "tests": "tests",
              "clients": "clients"}
    for k in SECTIONS:
        if k == "tests" and res.get("tests_skipped"):
            continue
        if k == "clients" and not res.get("clients_db"):
            continue
        rows, more = res[k], res["truncated"].get(k, 0)
        out.append(f"{labels[k]} ({res['counts'][k]})")
        for r in rows:
            if k == "changed":
                if r.get("new"):
                    out.append(f"  {_loc(r)}  {r['name'] or '(whole file)'}  (new, not in graph)")
                else:
                    tail = ((" depth 2 (deep path)" if r.get("deep") else "") + ("  (new in PR)" if r.get("new_in_pr") else "")
                            + ("  stale: re-read" if r.get("stale") else "")
                            + ("  [already on base]" if r.get("since") == "already on base" else ""))
                    out.append(f"  {_loc(r)}  {r['name']}  ({r['kind']}){tail}")
            elif k in ("callers", "callees"):
                hop = f"  hop {r['hop']}" if r["hop"] > 1 else ""
                arrow = "->" if k == "callers" else "<-"
                kind = "reads const" if r.get("reads_const") else r["kind"]
                out.append(f"  {_loc(r)}  {r['name']}  ({kind})  {arrow} {r['via']}{hop}{_st_tail(r)}")
            elif k == "tests":
                extra = f", {r['tests']} tests" if r.get("tests", 1) > 1 else ""
                out.append(f"  {_loc(r)}  {r['name']}  ({r['kind']}{extra})  -> {r['via']}{_st_tail(r)}")
            else:
                out.append(f"  {_loc(r)}  {r['name']}  ({r['kind']})  {r['endpoint']} -> {r['via']}{_st_tail(r)}")
        if not rows and not more:
            out.append("  (none)")
        if more:
            out.append(f"  … {more} more (use --limit)")
    if "siblings" in res:
        rows = res["siblings"]
        out.append(f"Siblings not changed ({sib_count(len(rows), res['counts'].get('siblings', len(rows)))})")
        for r in rows:
            out.append(f"  {_loc(r)}  {r['name']}  ({r['kind']})  sibling of {', '.join(r['of'])}: "
                       f"{'; '.join(r['why'])}{_st_tail(r)}")
        if not rows:
            out.append("  (none)")
        if res.get("siblings_more"):
            out.append(f"  … {res['siblings_more']} more (--siblings-limit 0 for all)")
    if res.get("settings"):
        out.append(f"Changed settings / feature flags ({len(res['settings'])})")
        for srow in res["settings"]:
            rd = ", ".join(f"{x['name']} ({x['file']}:{x['line']})" for x in srow["readers"][:10]) or "(none)"
            out.append(f"  setting:{srow['name']}  readers: {rd}" + ("  written, never read in indexed code" if not srow["readers"] else ""))
    if res.get("duplicates"):
        from .reuse import dup_line
        out.append(f"Possible duplicates ({len(res['duplicates'])})")
        out += [f"  {_loc(d)}  {dup_line(d)}" + ("  [already on base]" if d.get("since") == "already on base" else "")
                for d in res["duplicates"]]
    if "phpunit_command" in res:
        out.append("phpunit")
        out.append(f"  {res['phpunit_command']}")
    if res.get("not_indexed"):
        out.append("changed files with no symbol in the graph: " + ", ".join(res["not_indexed"][:10])
                   + (f" … {len(res['not_indexed']) - 10} more" if len(res["not_indexed"]) > 10 else ""))
    return "\n".join(out)


def setting_changes(st, changes: list[dict], prefix: str = "") -> list[dict]:
    """Settings / feature flags whose READS_SETTING / WRITES_SETTING sites are on changed lines, with their readers."""
    lines: dict[str, set] = {}
    whole = set()
    for ch in changes:
        p = prefix + ch["path"]
        if ch["status"] in ("A", "D"):
            whole.add(p)
        ls = lines.setdefault(p, set())
        for a, b in (ch.get("new") or []) + (ch.get("old") or []):
            ls.update(range(a, b + 1))
        for g in (ch.get("new_gap") or []) + (ch.get("old_gap") or []):
            ls.update((g, g + 1))
    if not lines:
        return []
    found: dict[str, dict] = {}
    for e in st.q("SELECT src, dst, kind, file, line FROM edges WHERE kind IN ('READS_SETTING', 'WRITES_SETTING')"):
        f = e["file"]
        if f in lines and (f in whole or e["line"] in lines[f]):
            found.setdefault(e["dst"], {"id": e["dst"], "name": e["dst"][len("setting:"):], "sites": []})["sites"].append(
                {"file": f, "line": e["line"], "kind": e["kind"]})
    out = []
    for sid, row in sorted(found.items()):
        row["readers"] = [{"id": r["src"], "name": Q.short_id(r["src"]), "file": r["file"], "line": r["line"]}
                          for r in st.q("SELECT src, file, line FROM edges WHERE dst=? AND kind='READS_SETTING' ORDER BY file, line", (sid,))]
        row["writers"] = [{"id": r["src"], "name": Q.short_id(r["src"]), "file": r["file"], "line": r["line"]}
                          for r in st.q("SELECT src, file, line FROM edges WHERE dst=? AND kind='WRITES_SETTING' ORDER BY file, line", (sid,))]
        out.append(row)
    return out


def to_json(res: dict) -> str:
    return json.dumps(res, indent=1, default=str)
