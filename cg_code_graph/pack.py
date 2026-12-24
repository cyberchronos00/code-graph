"""Token-budgeted context packing (`cg pack` / MCP `pack`).

Given a target symbol, a file, or a git diff, assemble the highest-value
edit context that fits a token budget: the target body, 1-hop signatures,
covering tests, nearby helpers, and existing primitives in the same area.
Ranking and truncation are deterministic.
The existing `cg pack --db` bundle command stays available when no context
inputs are given.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import query as Q
from .core.store import GraphStore

DEFAULT_BUDGET = 4000
MIN_BUDGET = 48
MAX_BUDGET = 100_000

# 1-hop neighbour edges: calls, types / interfaces, and route / API / schema contracts.
_NEIGHBOR_OUT = tuple(dict.fromkeys(
    list(Q.CALL_LIKE) + [
        "IMPLEMENTS", "EXTENDS", "USES_TRAIT", "USES_TYPE", "REFERENCES_TYPE",
        "INSTANTIATES", "USES_SCHEMA", "DEFINES", "USES_I18N",
    ]
))
_NEIGHBOR_IN = tuple(dict.fromkeys(
    list(Q.CALL_LIKE) + ["IMPLEMENTS", "EXTENDS", "USES_TRAIT", "INSTANTIATES", "USES_I18N"]
))
_TYPE_EDGES = frozenset({"IMPLEMENTS", "EXTENDS", "USES_TRAIT", "USES_TYPE", "REFERENCES_TYPE"})
_CONTRACT_EDGES = frozenset({
    "ROUTES_TO", "HANDLED_BY", "HTTP_CALLS", "MATCHES_ROUTE", "USES_SCHEMA", "DEFINES",
    "SENDS_TO", "RECEIVED_BY", "USES_I18N",
})
_HELPER_KINDS = frozenset({"function", "method", "class", "component", "composable"})
_SKIP_KINDS = frozenset({"module", "file", "field"})
_CONTRACT_KINDS = frozenset({"route", "http", "schema", "endpoint", "page", "i18n"})


def estimate_tokens(text: str | None) -> int:
    """Deterministic token estimate: 4 characters per token, rounded up. Empty text is 0."""
    if not text:
        return 0
    return (len(text) + 3) // 4


def clamp_budget(budget) -> int:
    try:
        n = int(budget)
    except (TypeError, ValueError):
        n = DEFAULT_BUDGET
    if n <= 0:
        raise ValueError("budget must be a positive integer")
    return min(MAX_BUDGET, max(MIN_BUDGET, n))


def _row(st: GraphStore, nid: str) -> dict | None:
    n = st.node(nid)
    if not n:
        return None
    return {"id": n["id"], "kind": n["kind"], "name": n["name"], "fqn": n["fqn"],
            "file": n["file"], "line": n["line"], "end_line": n["end_line"],
            "module": n["module"], "lang": n["lang"], "entry_kind": n["entry_kind"]}


def _loc(row: dict | None) -> str:
    if not row:
        return "?"
    f, line = row.get("file"), row.get("line")
    if f and line:
        return f"{f}:{line}"
    return f or "?"


def _source_roots(st: GraphStore, root: str | None) -> list[str]:
    """Checkouts that may hold a node's file: explicit root, indexed root, combined-graph sources, cwd."""
    roots: list[str] = []

    def add(path) -> None:
        if path and str(path) not in roots:
            roots.append(str(path))

    add(root)
    meta = st.meta() or {}
    add(meta.get("root"))
    for db in (meta.get("sources") or {}).values():
        try:
            src = GraphStore(str(db))
            try:
                add((src.meta() or {}).get("root"))
            finally:
                src.db.close()
        except Exception:  # noqa: BLE001
            continue
    add(os.getcwd())
    return roots


def _resolve_file(file: str | None, roots: list[str], repos: list[str] | None = None) -> str | None:
    if not file:
        return None
    candidates = []
    if os.path.isabs(file):
        candidates.append(file)
    rels = [file]
    if repos:
        for repo in repos:
            prefix = repo.rstrip("/") + "/"
            if file.startswith(prefix):
                rels.append(file[len(prefix):])
    for base in roots:
        for rel in rels:
            candidates.append(os.path.join(base, rel) if not os.path.isabs(rel) else rel)
    candidates.extend(rels)
    return next((p for p in candidates if os.path.isfile(p)), None)


def _read_span(path: str, start: int, end: int | None, max_lines: int, display: str | None = None) -> tuple[str, bool]:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return "", False
    lo = max(1, start)
    hi = end if (end and end >= lo) else lo
    hi = min(len(lines), hi)
    body = lines[lo - 1:hi]
    truncated = len(body) > max_lines
    body = body[:max_lines]
    numbered = [f"{lo + i}| {text}" for i, text in enumerate(body)]
    header = f"{display or path}:{lo}-{hi}"
    text = header + "\n" + "\n".join(numbered)
    if truncated:
        text += f"\n... (truncated, {hi - lo + 1 - max_lines} more lines)"
    return text, truncated


def _sig_line(st: GraphStore, row: dict, roots: list[str] | None = None, repos: list[str] | None = None) -> str:
    """First source line of the symbol, or its name when the file is missing."""
    sn = Q.snippet(st, row["id"], max_lines=1)
    if sn.get("status") == "ok" and sn.get("lines"):
        return (sn["lines"][0][1] or "").strip() or (row.get("name") or Q.short_id(row["id"]))
    path = _resolve_file(row.get("file"), roots or [], repos)
    if path and row.get("line"):
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").split("\n")
            idx = int(row["line"]) - 1
            if 0 <= idx < len(lines) and lines[idx].strip():
                return lines[idx].strip()
        except OSError:
            pass
    return row.get("name") or Q.short_id(row["id"])


def _snippet_text(st: GraphStore, nid: str, max_lines: int = 80, roots: list[str] | None = None,
                  repos: list[str] | None = None) -> tuple[str, bool]:
    sn = Q.snippet(st, nid, max_lines=max_lines)
    if sn.get("status") == "ok":
        return Q.render_snippet(sn), bool(sn.get("truncated"))
    row = _row(st, nid)
    if not row or not row.get("line"):
        return "", False
    path = _resolve_file(row.get("file"), roots or [], repos)
    if not path:
        return "", False
    return _read_span(path, int(row["line"]), row.get("end_line"), max_lines, display=row.get("file"))


def _role_of(edge: str, kind: str | None, direction: str) -> str:
    if edge in _TYPE_EDGES or (kind or "") in ("interface", "trait", "class", "enum", "type"):
        return "type"
    if edge in _CONTRACT_EDGES or (kind or "") in _CONTRACT_KINDS:
        return "contract"
    return "caller" if direction == "in" else "callee"


def _neighbors(st: GraphStore, nid: str, roots: list[str] | None = None,
               repos: list[str] | None = None) -> list[dict]:
    rows: list[dict] = []
    seen: set[tuple] = set()

    def add(other: str, edge: str, direction: str, file, line, confidence) -> None:
        key = (other, edge, direction)
        if other == nid or key in seen:
            return
        seen.add(key)
        node = _row(st, other) or {"id": other, "kind": other.split(":", 1)[0],
                                   "name": Q.short_id(other), "file": file, "line": line}
        if node.get("kind") in _SKIP_KINDS:
            return
        role = _role_of(edge, node.get("kind"), direction)
        rows.append({
            "id": other, "kind": node.get("kind"), "name": node.get("name") or Q.short_id(other),
            "file": node.get("file") or file, "line": node.get("line") or line,
            "edge": edge, "role": role, "direction": direction,
            "confidence": confidence,
            "signature": _sig_line(st, node, roots, repos) if node.get("file") else (node.get("name") or ""),
        })

    q_out = ",".join("?" * len(_NEIGHBOR_OUT))
    for e in st.q(f"SELECT dst, kind, file, line, confidence FROM edges WHERE src=? AND kind IN ({q_out}) "
                  "ORDER BY kind, file, line, dst", (nid, *_NEIGHBOR_OUT)):
        add(e["dst"], e["kind"], "out", e["file"], e["line"], e["confidence"])
    q_in = ",".join("?" * len(_NEIGHBOR_IN))
    for e in st.q(f"SELECT src, kind, file, line, confidence FROM edges WHERE dst=? AND kind IN ({q_in}) "
                  "ORDER BY kind, file, line, src", (nid, *_NEIGHBOR_IN)):
        add(e["src"], e["kind"], "in", e["file"], e["line"], e["confidence"])
    role_rank = {"caller": 0, "callee": 1, "type": 2, "contract": 3}
    rows.sort(key=lambda r: (role_rank.get(r["role"], 9), r.get("file") or "", r.get("line") or 0, r["id"], r["edge"]))
    return rows


def _reuse_count(st: GraphStore, nid: str) -> int:
    row = st.q("SELECT COUNT(*) c FROM edges WHERE dst=? AND kind IN ('CALLS', 'INSTANTIATES', 'REFERENCES_FN')",
               (nid,))
    return int(row[0]["c"]) if row else 0


def _helpers(st: GraphStore, seeds: list[dict], skip: set[str], roots: list[str] | None = None,
             repos: list[str] | None = None) -> list[dict]:
    files = {(s.get("file") or "").replace("\\", "/") for s in seeds if s.get("file")}
    if not files:
        return []
    found = []
    seen: set[str] = set()
    queries = []
    for f in sorted(files):
        queries.append(("SELECT id, kind, name, fqn, file, line, end_line, module, lang FROM nodes "
                        "WHERE file=? AND kind IN ('function', 'method', 'class', 'component', 'composable') "
                        "ORDER BY line, id", (f,)))
    for sql, params in queries:
        for raw in st.q(sql, params):
            row = dict(raw)
            if row["id"] in skip or row["id"] in seen or row["kind"] not in _HELPER_KINDS:
                continue
            f = (row.get("file") or "").replace("\\", "/")
            if "/tests/" in f"/{f}" or f.startswith("tests/") or f.endswith("_test.py"):
                continue
            seen.add(row["id"])
            reuse = _reuse_count(st, row["id"])
            found.append({**row, "reuse": reuse, "role": "helper",
                          "signature": _sig_line(st, row, roots, repos)})
    found.sort(key=lambda r: (-r["reuse"], r.get("file") or "", r.get("line") or 0, r["id"]))
    return found[:8]


def _tests_for_seeds(st: GraphStore, seed_ids: list[str], root: str | None) -> list[dict]:
    from .tests_for import tests_for
    if not seed_ids:
        return []
    res = tests_for(st, symbols=seed_ids, root=root, depth=3)
    rows = []
    for t in res.get("tests") or []:
        rows.append({
            "id": t.get("test") or t.get("id"),
            "name": t.get("name"),
            "file": t.get("file"),
            "line": t.get("line"),
            "reason": t.get("reason"),
            "hops": t.get("hops"),
            "role": "test",
        })
    rows.sort(key=lambda r: (r.get("hops") if r.get("hops") is not None else 99,
                             r.get("file") or "", r.get("line") or 0, r.get("id") or ""))
    return rows


def _read_ranges(root: str | None, path: str, ranges, roots: list[str] | None = None,
                 repos: list[str] | None = None) -> str:
    if not path:
        return ""
    src_path = _resolve_file(path, list(roots or []) + ([root] if root else []), repos)
    if not src_path:
        return ""
    try:
        lines = Path(src_path).read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return ""
    if not ranges:
        body = lines[:80]
        start = 1
    else:
        lo = min(a for a, _ in ranges)
        hi = max(b for _, b in ranges)
        lo, hi = max(1, lo), min(len(lines), hi)
        body = lines[lo - 1:hi]
        start = lo
    numbered = [f"{start + i}| {text}" for i, text in enumerate(body)]
    return f"{path}:{start}-{start + len(body) - 1}\n" + "\n".join(numbered)


def confidence_summary(st: GraphStore, node_ids: list[str] | None = None, db: str | None = None,
                       root: str | None = None) -> dict:
    """Concise extraction + freshness metadata for a packed target or a query answer."""
    from .coverage import completeness_for, for_graph, NODE_LANG, _lang_of_file
    from .freshness import concise, inspect

    ids = [i for i in dict.fromkeys(node_ids or []) if i]
    langs: dict[str, str] = {}
    files: list[str] = []
    if ids:
        for i in range(0, len(ids), 200):
            chunk = ids[i:i + 200]
            q = ",".join("?" * len(chunk))
            for r in st.q(f"SELECT file, lang FROM nodes WHERE id IN ({q})", chunk):
                f = r["file"] or ""
                if f:
                    files.append(f)
                lang = NODE_LANG.get(r["lang"] or "") or _lang_of_file(f)
                if lang:
                    langs.setdefault(lang, "")
    try:
        covs = for_graph(st)
    except Exception:  # noqa: BLE001
        covs = {}
    modes = []
    for cov in covs.values():
        if not cov:
            continue
        for e in cov.get("languages") or []:
            lang = e.get("language")
            if langs and lang not in langs:
                continue
            status = e.get("status") or "unknown"
            langs[lang] = status
            modes.append(status)
    if not langs:
        extraction = "unknown"
    elif all(m == "exact" for m in modes) and modes:
        extraction = "exact"
    elif any(m == "exact" for m in modes) and any(m != "exact" for m in modes):
        extraction = "mixed"
    elif modes:
        extraction = modes[0] if len(set(modes)) == 1 else "mixed"
    else:
        extraction = "unknown"
    try:
        comp = completeness_for(st, ids) if ids else completeness_for(st, whole=True)
    except Exception:  # noqa: BLE001
        comp = {"complete": False}
    db_path = db or getattr(st, "path", None)
    fresh = {"status": "unknown"}
    if db_path:
        try:
            fresh = concise(inspect(str(db_path), root or (st.meta() or {}).get("root")))
        except Exception:  # noqa: BLE001
            fresh = {"status": "unknown"}
    languages = {k: (v or "unknown") for k, v in sorted(langs.items()) if k}
    return {
        "extraction": extraction,
        "languages": languages,
        "complete": bool(comp.get("complete")),
        "freshness": fresh.get("status") or "unknown",
        "indexed_at": fresh.get("indexed_at"),
        "git_head": fresh.get("git_head"),
    }


def confidence_line(conf: dict) -> str:
    langs = conf.get("languages") or {}
    bits = [f"{lang} {mode}" for lang, mode in langs.items()]
    lang_txt = ", ".join(bits) if bits else (conf.get("extraction") or "unknown")
    fresh = conf.get("freshness") or "unknown"
    complete = "complete" if conf.get("complete") else "partial"
    return f"confidence: {lang_txt}; {complete}; graph {fresh}"


def _resolve_seeds(st: GraphStore, *, target: str | None, files: list[str] | None,
                   changes: list[dict] | None) -> tuple[str, list[dict], list[str], dict]:
    """Return (mode, seed rows, unresolved specs, extra diff payload)."""
    extra: dict = {}
    unresolved: list[str] = []
    seeds: list[dict] = []
    seen: set[str] = set()

    def take(nid: str) -> None:
        if nid in seen:
            return
        row = _row(st, nid)
        if not row or row["kind"] in _SKIP_KINDS:
            return
        seen.add(nid)
        seeds.append(row)

    if changes:
        from .tests_for import symbols_for_changes
        ids, file_rows, not_indexed = symbols_for_changes(st, changes)
        extra = {"files": file_rows, "not_indexed": not_indexed, "changes": [
            {"path": c.get("path"), "status": c.get("status"), "ranges": c.get("ranges")}
            for c in changes
        ]}
        for i in ids:
            take(i)
        unresolved.extend(not_indexed)
        mode = "diff"
    elif files:
        mode = "file"
        for path in files:
            ids = Q.file_symbols(st, path)
            if not ids:
                ids = Q.resolve_targets(st, path)
            if not ids:
                unresolved.append(path)
            for i in ids:
                take(i)
    else:
        mode = "target"
        spec = (target or "").strip()
        if not spec:
            return mode, [], ["(no target)"], extra
        ids = list(dict.fromkeys(Q.resolve_targets(st, spec)))
        if not ids:
            ids = Q.file_symbols(st, spec)
        if not ids:
            unresolved.append(spec)
        elif len(ids) > 1 and not spec.startswith(("table:", "route:", "page:")):
            # keep a stable, innermost-first order; packing uses every match as a seed
            ids = sorted(ids, key=lambda i: (
                (_row(st, i) or {}).get("file") or "",
                (_row(st, i) or {}).get("line") or 0, i))
        for i in ids:
            take(i)
    seeds.sort(key=lambda r: (r.get("file") or "", r.get("line") or 0, r["id"]))
    return mode, seeds, unresolved, extra


def _item(section: str, priority: int, kind: str, text: str, *, ident: str | None = None,
          expandable: str | None = None, meta: dict | None = None) -> dict:
    return {"section": section, "priority": priority, "kind": kind, "id": ident,
            "text": text, "expand": expandable, "meta": meta or {},
            "tokens": estimate_tokens(text)}


def _header(mode: str, target: str | None, budget: int, conf: dict) -> str:
    label = target or mode
    return "\n".join([
        f"# pack {label}",
        confidence_line(conf),
        f"budget: 0/{budget} tokens",
    ])


def _footer(used: int, budget: int, omitted: dict, truncated_sections: list[str]) -> str:
    bits = [f"{k} {v}" for k, v in omitted.items() if v]
    omit = ", ".join(bits) if bits else "none"
    trunc = ", ".join(truncated_sections) if truncated_sections else "none"
    return f"omitted: {omit}\ntruncated_sections: {trunc}\nbudget: {used}/{budget} tokens"


def _fit_text(text: str, room_tokens: int) -> tuple[str, bool]:
    """Cut `text` so its estimate fits `room_tokens`. Keeps whole lines when possible."""
    if room_tokens <= 0:
        return "", True
    if estimate_tokens(text) <= room_tokens:
        return text, False
    # 4 chars per token; leave a truncation marker
    marker = "\n... (truncated)"
    cap = max(0, room_tokens * 4 - len(marker))
    if cap <= 0:
        return "", True
    cut = text[:cap]
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    return (cut + marker) if cut else marker.strip(), True


def pack(st: GraphStore, *, target: str | None = None, files: list[str] | None = None,
         diff: str | None = None, since: str | None = None, budget: int = DEFAULT_BUDGET,
         root: str | None = None, changes: list[dict] | None = None) -> dict:
    """Build a deterministic, token-budgeted context pack."""
    budget = clamp_budget(budget)
    root = root or (st.meta() or {}).get("root") or os.getcwd()
    roots = _source_roots(st, root)
    repos = list((st.meta() or {}).get("repos") or [])
    collected = list(changes or [])
    if not collected and (diff is not None or since):
        from .tests_for import collect_changes
        collected, _label = collect_changes(root, diff=diff, since=since, files=None)
    file_list = [f for f in (files or []) if f]
    mode, seeds, unresolved, extra = _resolve_seeds(
        st, target=target, files=file_list or None, changes=collected or None)
    seed_ids = [s["id"] for s in seeds]
    conf = confidence_summary(st, seed_ids, db=getattr(st, "path", None), root=root)

    neighbors: list[dict] = []
    seen_n: set[str] = set()
    for seed in seeds:
        for nb in _neighbors(st, seed["id"], roots, repos):
            if nb["id"] in seen_n or nb["id"] in seed_ids:
                continue
            seen_n.add(nb["id"])
            neighbors.append(nb)
    tests = _tests_for_seeds(st, seed_ids, root)
    helpers = _helpers(st, seeds, set(seed_ids) | seen_n, roots, repos)
    area_files = [s.get("file") for s in seeds if s.get("file")]
    if mode == "diff":
        area_files.extend(ch.get("path") for ch in (extra.get("changes") or []) if ch.get("path"))
    from .primitives import PACK_LIMIT, PACK_MIN_CALLERS, compact_line, for_area
    primitives = for_area(st, area_files, limit=PACK_LIMIT, min_callers=PACK_MIN_CALLERS, root=root)
    skip_prim = set(seed_ids) | seen_n | {h["id"] for h in helpers}
    primitives = [p for p in primitives if p.get("id") not in skip_prim]

    # Candidate items in pack order.
    items: list[dict] = []
    hunks_text = []
    if mode == "diff":
        for ch in extra.get("changes") or []:
            ht = _read_ranges(root, ch.get("path") or "", ch.get("ranges"), roots, repos)
            if ht:
                hunks_text.append(ht)
                items.append(_item("target", 1, "hunk", ht, ident=ch.get("path"),
                                   meta={"path": ch.get("path"), "status": ch.get("status")}))
    for seed in seeds:
        sig = _sig_line(st, seed, roots, repos)
        compact = f"{seed['kind']} {seed.get('fqn') or seed.get('name')}  {_loc(seed)}\n  {sig}"
        body, _trunc = _snippet_text(st, seed["id"], max_lines=200, roots=roots, repos=repos)
        items.append(_item("target", 1, "definition", compact, ident=seed["id"],
                           expandable=body or None, meta=seed))

    for nb in neighbors:
        compact = (f"{nb['role']} {nb.get('name')}  {_loc(nb)}  {nb['edge']}"
                   f"\n  {nb.get('signature') or ''}".rstrip())
        body, _ = _snippet_text(st, nb["id"], max_lines=40, roots=roots, repos=repos)
        items.append(_item("neighbors", 2, "signature", compact, ident=nb["id"],
                           expandable=body or None, meta=nb))

    for t in tests:
        compact = f"test {t.get('name')}  {_loc(t)}  {t.get('reason') or ''}  hops={t.get('hops')}"
        body, _ = _snippet_text(st, t["id"], max_lines=24, roots=roots, repos=repos) if t.get("id") else ("", False)
        items.append(_item("tests", 3, "test", compact, ident=t.get("id"),
                           expandable=body or None, meta=t))

    for h in helpers:
        compact = (f"helper {h.get('name')}  {_loc(h)}  reuse={h.get('reuse', 0)}"
                   f"\n  {h.get('signature') or ''}".rstrip())
        body, _ = _snippet_text(st, h["id"], max_lines=24, roots=roots, repos=repos)
        items.append(_item("helpers", 3, "helper", compact, ident=h["id"],
                           expandable=body or None, meta=h))

    for p in primitives:
        compact = "primitive " + compact_line(p).replace("\n  ", "  ")
        items.append(_item("primitives", 3, "primitive", compact, ident=p.get("id"), meta=p))

    packed, omitted, truncated_sections, expansions = _fill(items, budget, mode, target, conf)
    used_sections = []
    for it in packed:
        used_sections.append({
            "section": it["section"], "priority": it["priority"], "kind": it["kind"],
            "id": it.get("id"), "text": it["text"], "tokens": estimate_tokens(it["text"]),
            "expanded": it.get("id") in expansions,
        })

    result = {
        "mode": mode,
        "target": target,
        "files": file_list,
        "budget": budget,
        "tokens_used": 0,
        "truncated": bool(omitted) or bool(truncated_sections),
        "truncated_sections": truncated_sections,
        "omitted": omitted,
        "unresolved": unresolved,
        "confidence": conf,
        "seeds": [{"id": s["id"], "kind": s["kind"], "name": s.get("name"),
                   "file": s.get("file"), "line": s.get("line")} for s in seeds],
        "primitives": [{
            "id": p.get("id"), "name": p.get("name"), "kind": p.get("kind"),
            "file": p.get("file"), "line": p.get("line"),
            "fan_in_files": p.get("fan_in_files"), "fan_in_edges": p.get("fan_in_edges"),
            "exported": p.get("exported"), "categories": p.get("categories"),
            "signature": p.get("signature"),
        } for p in primitives],
        "sections": used_sections,
        "diff": extra if mode == "diff" else None,
    }
    md = render(result)
    # Re-measure after render so tokens_used matches the emitted markdown.
    result["markdown"] = md
    result["tokens_used"] = estimate_tokens(md)
    # If the rendered markdown overshoots (footer digits), drop the last expandable / item and retry.
    guard = 0
    while result["tokens_used"] > budget and packed and guard < 200:
        guard += 1
        last = packed[-1]
        if last.get("id") in expansions:
            expansions.discard(last["id"])
            last["text"] = last.get("_compact") or last["text"]
            truncated_sections = list(dict.fromkeys(truncated_sections + [last["section"]]))
        else:
            dropped = packed.pop()
            omitted[dropped["section"]] = omitted.get(dropped["section"], 0) + 1
            truncated_sections = list(dict.fromkeys(truncated_sections + [dropped["section"]]))
        result["sections"] = [{
            "section": it["section"], "priority": it["priority"], "kind": it["kind"],
            "id": it.get("id"), "text": it["text"], "tokens": estimate_tokens(it["text"]),
            "expanded": it.get("id") in expansions,
        } for it in packed]
        result["omitted"] = omitted
        result["truncated_sections"] = truncated_sections
        result["truncated"] = True
        md = render(result)
        result["markdown"] = md
        result["tokens_used"] = estimate_tokens(md)
    if result["tokens_used"] > budget:
        # Last resort: emit a stub that still reports the miss and stays inside the budget.
        stub = (f"# pack {target or mode}\n{confidence_line(conf)}\n"
                f"truncated_sections: budget\nbudget: {budget}/{budget} tokens")
        fitted, _ = _fit_text(stub, budget)
        result["markdown"] = fitted
        result["tokens_used"] = estimate_tokens(fitted)
        result["truncated"] = True
        result["truncated_sections"] = list(dict.fromkeys(truncated_sections + ["budget"]))
    # Keep JSON tokens_used aligned with the markdown form agents actually read.
    result["tokens_used"] = estimate_tokens(result["markdown"])
    return result


def _fill(items: list[dict], budget: int, mode: str, target: str | None, conf: dict
          ) -> tuple[list[dict], dict, list[str], set]:
    """Greedy pack: compact forms in priority order, then snippet expansions."""
    header = _header(mode, target, budget, conf)
    # Reserve footer room with worst-case counts.
    footer_reserve = estimate_tokens(_footer(budget, budget, {
        "target": 99, "neighbors": 99, "tests": 99, "helpers": 99, "primitives": 99},
        ["target", "neighbors", "tests", "helpers", "primitives"]))
    header_tokens = estimate_tokens(header) + footer_reserve + 2
    room = max(0, budget - header_tokens)

    packed: list[dict] = []
    omitted = {"target": 0, "neighbors": 0, "tests": 0, "helpers": 0, "primitives": 0}
    truncated_sections: list[str] = []
    expansions: set = set()

    # Pass 1: compact forms. Target definitions keep a reserved slice so 1-hop
    # signatures still fit when a body is large.
    compact_items = items
    target_compacts = [it for it in compact_items if it["section"] == "target"]
    neighbor_compacts = [it for it in compact_items if it["section"] == "neighbors"]
    reserve_neighbors = min(
        sum(it["tokens"] + 1 for it in neighbor_compacts),
        max(0, room // 3),
    )

    def take_compact(it: dict, available: int) -> int:
        text = it["text"]
        need = estimate_tokens(text) + 1
        if need <= available:
            packed.append({**it, "_compact": text, "text": text})
            return available - need
        if it["section"] == "target" and available > 8:
            fitted, cut = _fit_text(text, available - 1)
            if fitted:
                packed.append({**it, "_compact": text, "text": fitted})
                if cut and "target" not in truncated_sections:
                    truncated_sections.append("target")
                return 0
        omitted[it["section"]] = omitted.get(it["section"], 0) + 1
        if it["section"] not in truncated_sections:
            truncated_sections.append(it["section"])
        return available

    # Target compact + reserved neighbour signatures first.
    target_room = max(0, room - reserve_neighbors)
    for it in target_compacts:
        # Leave neighbour reserve intact until targets are placed.
        before = target_room
        target_room = take_compact(it, target_room)
        room -= (before - target_room)
    for it in neighbor_compacts:
        room = take_compact(it, room)
    for it in compact_items:
        if it["section"] in ("target", "neighbors"):
            continue
        room = take_compact(it, room)

    # Pass 2: expand target bodies first, then neighbour / test / helper snippets.
    by_id = {it.get("id"): it for it in packed if it.get("id")}
    expand_order = [it for it in packed if it["section"] == "target"] + \
                   [it for it in packed if it["section"] != "target"]
    for it in expand_order:
        body = it.get("expand")
        if not body:
            continue
        extra = estimate_tokens(body) + 1
        if extra <= room:
            it["text"] = it["_compact"] + "\n" + body
            expansions.add(it.get("id"))
            room -= extra
            continue
        # Partial expansion of the target body is useful; skip partial neighbour snippets.
        if it["section"] == "target" and room > 12:
            fitted, cut = _fit_text(body, room - 1)
            if fitted:
                it["text"] = it["_compact"] + "\n" + fitted
                expansions.add(it.get("id"))
                if cut and "target" not in truncated_sections:
                    truncated_sections.append("target")
                room = 0
        elif it["section"] not in truncated_sections:
            truncated_sections.append(it["section"])

    omitted = {k: v for k, v in omitted.items() if v}
    return packed, omitted, truncated_sections, expansions


def render(res: dict) -> str:
    """Markdown pack: header, packed sections, omission metadata, budget line."""
    budget = res.get("budget") or DEFAULT_BUDGET
    conf = res.get("confidence") or {}
    lines = [f"# pack {res.get('target') or res.get('mode') or 'context'}",
             confidence_line(conf)]
    if res.get("unresolved"):
        lines.append("unresolved: " + ", ".join(res["unresolved"]))
    current = None
    for it in res.get("sections") or []:
        sec = it.get("section")
        if sec != current:
            current = sec
            lines.append(f"## {sec}")
        lines.append(it.get("text") or "")
    omitted = res.get("omitted") or {}
    trunc = res.get("truncated_sections") or []
    # Placeholder used; replaced after measuring.
    body = "\n".join(lines)
    footer = _footer(0, budget, omitted, trunc)
    text = body + "\n" + footer
    used = estimate_tokens(text)
    footer = _footer(used, budget, omitted, trunc)
    text = body + "\n" + footer
    # Digit-width change can move the estimate by one; settle it.
    used2 = estimate_tokens(text)
    if used2 != used:
        footer = _footer(used2, budget, omitted, trunc)
        text = body + "\n" + footer
    return text


def to_json(res: dict) -> str:
    payload = {k: v for k, v in res.items() if k != "markdown"}
    payload["markdown"] = res.get("markdown") or render(res)
    return json.dumps(payload, indent=1, default=str)


def format_result(res: dict, fmt: str = "markdown") -> str:
    if (fmt or "markdown") == "json":
        return to_json(res)
    return res.get("markdown") or render(res)
