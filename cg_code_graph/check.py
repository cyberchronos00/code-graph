"""`cg check`: a pre-PR pass/fail gate over the graph overlay and the diff.

Combines the overlay and finding marks of `cg verify` with the review scope of
`cg diff-impact`: what changed, which symbols / routes / contracts it affects,
and which findings (siblings not changed, possible duplicates) are new in this
diff versus already on the base. Default gate: fail only on new findings so
pre-existing base issues do not fail a PR. `--all` includes those in the gate.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .core.store import GraphStore

NEW = "new in this PR"
OLD = "already on base"
ROUTE_KINDS = frozenset({"route", "http", "endpoint"})
CONTRACT_KINDS = frozenset({"table", "column", "setting", "config", "connection"})
SHOW = 12


class CheckError(ValueError):
    pass


def detect_base(root) -> str:
    """The branch a PR is compared with: origin/HEAD, else origin/main|master, else main|master."""
    from .affected import _git
    try:
        ref = _git(root, ["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"]).strip()
        if ref.startswith("refs/remotes/"):
            return ref[len("refs/remotes/"):]
        if ref:
            return ref
    except ValueError:
        pass
    for cand in ("origin/main", "origin/master", "main", "master"):
        try:
            _git(root, ["rev-parse", "--verify", "--quiet", cand])
            return cand
        except ValueError:
            continue
    return "HEAD"


def _rev_ok(root, ref: str) -> bool:
    from .affected import _git
    try:
        _git(root, ["rev-parse", "--verify", "--quiet", ref])
        return True
    except ValueError:
        return False


def _member_of(st, root, overlay) -> str | None:
    member = (overlay or {}).get("member")
    if member:
        return member
    meta = st.meta() or {}
    if not meta.get("repos"):
        return None
    try:
        from .overlay import pick_member
        return pick_member(meta, Path(root).resolve())
    except Exception:  # noqa: BLE001
        return None


def _in_scope(path: str | None, globs: list[str], member: str | None) -> bool:
    from .verify import _in_scope as inn
    return inn(path, globs, member)


def _loc(row: dict) -> str:
    f, line = row.get("file") or "?", row.get("line")
    return f"{f}:{line}" if line else str(f)


def _finding(kind: str, row: dict) -> dict:
    since = row.get("since") or NEW
    if kind == "sibling":
        return {"kind": "sibling", "id": row.get("id"), "name": row.get("name"),
                "file": row.get("file"), "line": row.get("line"),
                "of": row.get("of"), "why": row.get("why"), "since": since}
    return {"kind": "duplicate", "id": row.get("new"), "name": row.get("new_name"),
            "file": row.get("file"), "line": row.get("line"),
            "like": row.get("like_name") or row.get("like"), "why": row.get("why"),
            "since": since}


def _keep_scope(rows: list[dict], globs: list[str], member: str | None, file_key: str = "file") -> list[dict]:
    if not globs:
        return rows
    return [r for r in rows if _in_scope(r.get(file_key), globs, member)]


def _index_artifact(path: str | None, db: str, root: str) -> bool:
    """The graph DB and its sidecars are not part of the change under review."""
    if not path:
        return False
    rel_db = os.path.relpath(os.path.abspath(db), os.path.abspath(root)).replace("\\", "/")
    parent = os.path.dirname(rel_db)
    names = {rel_db, rel_db + "-shm", rel_db + "-wal", rel_db + ".cg-head",
             f"{parent}/.cg-head" if parent not in ("", ".") else ".cg-head"}
    return path.replace("\\", "/") in names


def run(db: str | None = None, *, root=None, base: str | None = None, head: str | None = None,
        scope: str | None = None, new_only: bool = False, include_all: bool = False) -> dict:
    """Shared by the CLI and MCP. Raises CheckError for a missing DB, a bad revision or a bad checkout."""
    from . import diff_impact as DI
    from .config import ConfigError, load as load_config
    from .overlay import OverlayError, build, default_root
    from .verify import find_db

    db = db or find_db(root)
    if not db:
        raise CheckError("no graph found: give --db (looked for out/graph.db, .codegraph/graph.db, graph.db)")
    if not os.path.isfile(db) or os.path.getsize(db) == 0:
        raise CheckError(f"no graph at {db}: run `cg index` first")
    main_st = GraphStore(db)
    query_st = main_st
    ov = None
    try:
        meta = main_st.meta() or {}
        root = str(root or default_root(meta.get("root")))
        if meta.get("repos") and not root:
            root = os.getcwd()
        if not os.path.isdir(root):
            root = os.getcwd()
        if not base:
            base = detect_base(root)
        if not _rev_ok(root, base):
            raise CheckError(f"unknown base revision {base!r}")
        if head and not _rev_ok(root, head):
            raise CheckError(f"unknown head revision {head!r}")
        try:
            dicfg = (load_config(root) or {}).get("diff_impact") or {}
        except ConfigError as ex:
            raise CheckError(str(ex)) from None

        notes: list[str] = []
        try:
            ov = build(db, root, head or None, quiet=True)
            query_st = GraphStore(ov["db"])
        except OverlayError as ex:
            notes.append(f"overlay failed ({ex}); checking against the graph without it")

        try:
            di = DI.diff_impact(query_st, db, root, base, head or None, depth=1, limit=0,
                                tests=True, overlay=ov, main_st=main_st if ov else None,
                                siblings=True, siblings_limit=dicfg.get("siblings_limit"),
                                duplicates=dicfg.get("duplicates", True), new_only=False)
        except ValueError as ex:
            raise CheckError(str(ex)) from None

        member = _member_of(query_st, root, ov)
        globs = [g.strip() for g in (scope or "").split(",") if g.strip()]
        files = [f for f in (di.get("files") or []) if not _index_artifact(f.get("path"), db, root)]
        changed = [c for c in (di.get("changed") or []) if c.get("id")
                   and not _index_artifact(c.get("file"), db, root)]
        callers = list(di.get("callers") or [])
        callees = list(di.get("callees") or [])
        tests = list(di.get("tests") or [])
        if globs:
            files = [f for f in files if _in_scope(f.get("path"), globs, member)]
            changed = _keep_scope(changed, globs, member)
            callers = _keep_scope(callers, globs, member)
            callees = _keep_scope(callees, globs, member)
            tests = _keep_scope(tests, globs, member)

        findings = [_finding("sibling", s) for s in (di.get("siblings") or [])]
        findings += [_finding("duplicate", d) for d in (di.get("duplicates") or [])]
        if globs:
            findings = [f for f in findings if _in_scope(f.get("file"), globs, member)]

        new_f = [f for f in findings if f.get("since") != OLD]
        old_f = [f for f in findings if f.get("since") == OLD]
        gate_new_only = not include_all
        blocking = findings if include_all else new_f
        shown_old = [] if new_only else old_f
        shown = new_f + shown_old

        routes = [c for c in changed if c.get("kind") in ROUTE_KINDS]
        routes += [r for r in callers + callees if r.get("kind") in ROUTE_KINDS]
        contracts = [c for c in changed if c.get("kind") in CONTRACT_KINDS]
        contracts += [r for r in callers + callees if r.get("kind") in CONTRACT_KINDS]
        # unique by id, keep order
        def uniq(rows):
            seen, out = set(), []
            for r in rows:
                k = r.get("id") or (r.get("file"), r.get("name"))
                if k in seen:
                    continue
                seen.add(k)
                out.append(r)
            return out
        routes, contracts = uniq(routes), uniq(contracts)

        marks = di.get("findings") or {}
        ok = not blocking
        return {
            "ok": ok,
            "status": "pass" if ok else "fail",
            "exit_code": 0 if ok else 1,
            "base": base,
            "head": head,
            "scope": scope or None,
            "new_only": gate_new_only,
            "all": bool(include_all),
            "db": db,
            "root": root,
            "overlay": ({"files": len(ov.get("files") or []), "cached": bool(ov.get("cached"))} if ov else None),
            "notes": notes,
            "counts": {
                "files": len(files),
                "changed": len(changed),
                "callers": len(callers),
                "callees": len(callees),
                "tests": len(tests),
                "routes": len(routes),
                "contracts": len(contracts),
                "findings_new": len(new_f),
                "findings_already_on_base": len(old_f),
                "blocking": len(blocking),
            },
            "files": files,
            "changed": changed,
            "affected": {"callers": callers, "callees": callees, "tests": tests,
                         "routes": routes, "contracts": contracts},
            "findings": shown,
            "findings_new": new_f,
            "findings_already_on_base": old_f,
            "marks": {"merge_base": marks.get("merge_base"), "base_moved": marks.get("base_moved")},
        }
    finally:
        try:
            main_st.db.close()
        except Exception:  # noqa: BLE001
            pass
        if query_st is not main_st:
            try:
                query_st.db.close()
            except Exception:  # noqa: BLE001
                pass


def _line_sym(row: dict) -> str:
    name = row.get("name") or row.get("id") or "?"
    kind = row.get("kind") or ""
    since = f"  [{row['since']}]" if row.get("since") == OLD else ""
    return f"  {name} ({kind}) {_loc(row)}{since}".rstrip()


def _line_finding(f: dict) -> str:
    tag = f"  [{f['since']}]" if f.get("since") == OLD else ""
    if f.get("kind") == "duplicate":
        return f"  duplicate {f.get('name')} {_loc(f)} like {f.get('like')}{tag}"
    of = f.get("of")
    of_s = ", ".join(of) if isinstance(of, list) else (of or "")
    why = f.get("why")
    why_s = "; ".join(why) if isinstance(why, list) else (why or "")
    extra = f" (of {of_s})" if of_s else ""
    extra += f": {why_s}" if why_s else ""
    return f"  sibling {f.get('name')} {_loc(f)}{extra}{tag}"


def render(res: dict) -> str:
    """Compact text summary: pass/fail, what changed, what it affects, findings."""
    c = res["counts"]
    head = res.get("head") or "working tree"
    lines = [
        f"check: {res['status'].upper()}  base {res['base']}  head {head}  "
        f"{c['files']} files, {c['changed']} symbols, {c['blocking']} blocking"
    ]
    if res.get("scope"):
        lines.append(f"scope: {res['scope']}")
    for n in res.get("notes") or []:
        lines.append(f"note: {n}")
    marks = res.get("marks") or {}
    lines.append(
        f"findings: {c['findings_new']} {NEW}, {c['findings_already_on_base']} {OLD}"
        + (f" (merge-base {marks['merge_base']}{', base moved on since' if marks.get('base_moved') else ''})"
           if marks.get("merge_base") else "")
        + ("; gate includes already on base" if res.get("all") else "; gate is new findings only")
    )
    if res.get("files"):
        lines.append("changed files:")
        for f in res["files"][:SHOW]:
            lines.append(f"  {f.get('status', '?')} {f.get('path')}")
        if len(res["files"]) > SHOW:
            lines.append(f"  … {len(res['files']) - SHOW} more")
    if res.get("changed"):
        lines.append("changed symbols:")
        for row in res["changed"][:SHOW]:
            lines.append(_line_sym(row))
        if len(res["changed"]) > SHOW:
            lines.append(f"  … {len(res['changed']) - SHOW} more")
    aff = res.get("affected") or {}
    for key, label in (("routes", "routes"), ("contracts", "contracts"),
                       ("callers", "callers"), ("tests", "tests")):
        rows = aff.get(key) or []
        if not rows:
            continue
        lines.append(f"affects {label}:")
        for row in rows[:SHOW]:
            lines.append(_line_sym(row) if key != "tests" else f"  {row.get('file')}")
        if len(rows) > SHOW:
            lines.append(f"  … {len(rows) - SHOW} more")
    new_f = [f for f in (res.get("findings") or []) if f.get("since") != OLD]
    old_shown = [f for f in (res.get("findings") or []) if f.get("since") == OLD]
    if new_f:
        lines.append("new findings:")
        lines += [_line_finding(f) for f in new_f[:SHOW]]
        if len(new_f) > SHOW:
            lines.append(f"  … {len(new_f) - SHOW} more")
    if old_shown:
        lines.append("already on base:")
        lines += [_line_finding(f) for f in old_shown[:SHOW]]
        if len(old_shown) > SHOW:
            lines.append(f"  … {len(old_shown) - SHOW} more")
    if not new_f and not old_shown:
        lines.append("no findings")
    return "\n".join(lines)


def to_json(res: dict) -> str:
    return json.dumps(res, indent=1, default=str)
