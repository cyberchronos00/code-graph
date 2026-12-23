"""Symbol-level branch overlap and conflict preview (`cg overlap` / MCP `overlap`).

Compares two or more git refs against a base. Each branch is diffed from
`merge-base(base, branch)` and the hunk line ranges are mapped to enclosing
graph symbols. Pairs are classified as:

- **direct**: both branches modify the same function, method, class, route or type
- **1-hop**: one branch modifies a callee / contract and the other modifies a
  direct caller, callee, or shared route / event / type consumer
- **same-file (benign)**: both branches edit one file on unrelated symbols

A deterministic merge order puts non-overlapping, smaller and more foundational
branches first. Pairs with a direct or 1-hop collision are flagged to rebase
and re-test together.
"""
from __future__ import annotations

import fnmatch
import json
from collections import defaultdict
from pathlib import Path

from . import query as Q
from .affected import _git, _symbols
from .check import detect_base
from .prbase import merge_base
from .query import CALL_LIKE
from .tests_for import _range_changes

SYMBOL_KINDS = frozenset({
    "function", "method", "class", "route", "type", "interface", "trait",
    "struct", "enum", "component", "composable", "store", "constructor",
    "http", "endpoint", "event", "message", "job", "channel", "page",
    "script",
})
CONTRACT_KINDS = frozenset({
    "route", "http", "endpoint", "event", "message", "job", "channel",
    "type", "interface", "trait", "struct", "enum", "class",
})
HOP_EDGES = tuple(dict.fromkeys(list(CALL_LIKE) + [
    "USES_TYPE", "REFERENCES_TYPE", "INSTANTIATES", "EXTENDS", "IMPLEMENTS",
    "REFERENCES",
]))
SKIP_KINDS = frozenset({"module", "file", "package", "crate", "mod", "test"})


def _rev_ok(root, ref: str) -> bool:
    try:
        _git(root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
        return True
    except ValueError:
        return False


def resolve_base(root, base: str | None) -> str:
    """`--base` when given; otherwise local main / master, then the PR base detector."""
    if base:
        if not _rev_ok(root, base):
            raise ValueError(f"unknown git revision {base!r}")
        return base
    for cand in ("main", "master"):
        if _rev_ok(root, cand):
            return cand
    found = detect_base(root)
    if found and _rev_ok(root, found):
        return found
    raise ValueError("could not auto-detect a base branch (tried main, master)")


def _short_ref(name: str) -> str:
    for prefix in ("refs/heads/", "refs/remotes/", "origin/"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name


def list_local_branches(root) -> list[str]:
    raw = _git(root, ["for-each-ref", "--format=%(refname:short)", "refs/heads/"])
    return sorted({line.strip() for line in raw.splitlines() if line.strip()})


def _pattern_ok(name: str, pattern: str | None) -> bool:
    if not pattern:
        return True
    if any(ch in pattern for ch in "*?["):
        return fnmatch.fnmatch(name, pattern)
    return pattern in name or fnmatch.fnmatch(name, pattern)


def resolve_branches(root, branches: list[str] | None, *, base: str,
                     all_branches: bool = False, pattern: str | None = None) -> list[str]:
    """Named refs, or local branches when `--all` / `--pattern` is set. Base is dropped."""
    named = [b.strip() for b in (branches or []) if b and str(b).strip()]
    discover = bool(all_branches or (pattern and not named))
    if discover:
        found = [b for b in list_local_branches(root) if _pattern_ok(b, pattern)]
        named = list(dict.fromkeys(named + found))
    elif pattern:
        named = [b for b in named if _pattern_ok(b, pattern)]
    base_short = _short_ref(base)
    out, seen = [], set()
    for ref in named:
        if not _rev_ok(root, ref):
            raise ValueError(f"unknown git revision {ref!r}")
        short = _short_ref(ref)
        # discovery skips the base; an explicit name is kept so `main HEAD` still compares
        if discover and (short == base_short or ref == base):
            continue
        key = ref if ref in ("HEAD", "head") else short
        if key in seen:
            continue
        seen.add(key)
        out.append(ref)
    if len(out) < 2:
        raise ValueError("need at least two branches to compare (pass names, --all, or --pattern)")
    return out


def _rows(st, ids: list[str]) -> dict[str, dict]:
    info = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        if not chunk:
            continue
        q = ",".join("?" * len(chunk))
        for r in st.q(
            f"SELECT id, kind, name, fqn, file, line, end_line, module, entry_kind FROM nodes WHERE id IN ({q})",
            chunk,
        ):
            info[r["id"]] = dict(r)
    return info


def _keep_symbol(node: dict | None) -> bool:
    if not node:
        return False
    kind = node.get("kind") or ""
    if kind in SKIP_KINDS:
        return False
    if node.get("entry_kind") == "test":
        return False
    return kind in SYMBOL_KINDS


def _sym_row(node: dict) -> dict:
    return {
        "id": node["id"],
        "kind": node.get("kind"),
        "name": node.get("name"),
        "fqn": node.get("fqn"),
        "file": node.get("file"),
        "line": node.get("line"),
    }


def map_branch(st, root, base: str, branch: str) -> dict:
    """Diff `merge-base(base, branch)..branch` and map hunks to graph symbols."""
    mb = merge_base(root, base, branch)
    if not mb:
        raise ValueError(f"no merge-base between {base!r} and {branch!r}")
    try:
        changes = _range_changes(root, f"{mb}..{branch}")
    except ValueError as ex:
        raise ValueError(f"{branch}: {ex}") from ex
    files, not_indexed, picked, seen = [], [], [], set()
    for change in changes:
        ids = [i for i in _symbols(st, change) if i not in seen]
        for i in ids:
            seen.add(i)
        if not ids:
            not_indexed.append(change["path"])
        files.append({
            "path": change["path"],
            "status": change.get("status") or "M",
            "symbols": 0,
            "ranges": change.get("ranges"),
        })
        picked.extend(ids)
    info = _rows(st, picked)
    symbols = []
    by_file: dict[str, list[str]] = defaultdict(list)
    for nid in picked:
        node = info.get(nid)
        if not _keep_symbol(node):
            continue
        row = _sym_row(node)
        symbols.append(row)
        if row.get("file"):
            by_file[row["file"]].append(nid)
    symbols.sort(key=lambda r: (r.get("file") or "", r.get("line") or 0, r["id"]))
    file_rows = []
    for fr in files:
        ids = by_file.get(fr["path"]) or []
        file_rows.append({**fr, "symbols": len(ids), "symbol_ids": ids})
    file_rows.sort(key=lambda r: r["path"])
    sha = ""
    try:
        sha = _git(root, ["rev-parse", "--verify", f"{branch}^{{commit}}"]).strip()
    except ValueError:
        sha = ""
    return {
        "name": branch,
        "sha": sha,
        "merge_base": mb,
        "files": file_rows,
        "symbols": symbols,
        "symbol_ids": [s["id"] for s in symbols],
        "not_indexed": sorted(set(not_indexed)),
        "file_count": len(file_rows),
        "symbol_count": len(symbols),
    }


def _hop_index(st, ids: list[str]) -> dict[str, list[tuple[str, str, str]]]:
    """id -> [(neighbour_id, edge_kind, direction in|out)]."""
    out: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    if not ids:
        return out
    kinds = ",".join("?" * len(HOP_EDGES))
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        q = ",".join("?" * len(chunk))
        args = list(HOP_EDGES) + chunk
        for r in st.q(
            f"SELECT src, dst, kind FROM edges WHERE kind IN ({kinds}) AND src IN ({q})",
            args,
        ):
            out[r["src"]].append((r["dst"], r["kind"], "out"))
        for r in st.q(
            f"SELECT src, dst, kind FROM edges WHERE kind IN ({kinds}) AND dst IN ({q})",
            args,
        ):
            out[r["dst"]].append((r["src"], r["kind"], "in"))
    return out


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def _label(info: dict, nid: str) -> dict:
    node = info.get(nid) or {}
    return {
        "id": nid,
        "kind": node.get("kind"),
        "name": node.get("name") or Q.short_id(nid),
        "fqn": node.get("fqn"),
        "file": node.get("file"),
        "line": node.get("line"),
    }


def _direct(a: dict, b: dict, info: dict) -> list[dict]:
    shared = sorted(set(a["symbol_ids"]) & set(b["symbol_ids"]))
    return [_label(info, nid) | {"branches": [a["name"], b["name"]]} for nid in shared]


def _one_hop(st, a: dict, b: dict, hops: dict, info: dict) -> list[dict]:
    """Caller/callee, contract/consumer, and shared route/event/type consumers."""
    sa, sb = set(a["symbol_ids"]), set(b["symbol_ids"])
    hits, seen = [], set()

    def add(kind: str, left: str, right: str, edge: str, via: str | None = None):
        key = (kind, left, right, edge, via or "")
        if key in seen or left == right:
            return
        seen.add(key)
        row = {
            "kind": kind,
            "edge": edge,
            "branches": [a["name"], b["name"]],
            "left": _label(info, left),
            "right": _label(info, right),
        }
        if via:
            row["via"] = _label(info, via)
        hits.append(row)

    for sid in sorted(sa):
        for nid, edge, direction in hops.get(sid) or []:
            if nid not in sb or nid in sa:
                continue
            left_kind = (info.get(sid) or {}).get("kind")
            right_kind = (info.get(nid) or {}).get("kind")
            if left_kind in CONTRACT_KINDS or right_kind in CONTRACT_KINDS:
                add("contract", sid, nid, edge)
            elif direction == "out":
                add("caller_callee", sid, nid, edge)
            else:
                add("caller_callee", nid, sid, edge)

    # shared contract: A and B each modify a consumer of the same route / event / type
    contracts_a: dict[str, set[str]] = defaultdict(set)
    contracts_b: dict[str, set[str]] = defaultdict(set)
    extra_ids = []
    for sid in sa:
        node = info.get(sid) or {}
        if node.get("kind") in CONTRACT_KINDS:
            contracts_a[sid].add(sid)
        for nid, _edge, _d in hops.get(sid) or []:
            extra_ids.append(nid)
    for sid in sb:
        node = info.get(sid) or {}
        if node.get("kind") in CONTRACT_KINDS:
            contracts_b[sid].add(sid)
        for nid, _edge, _d in hops.get(sid) or []:
            extra_ids.append(nid)
    extra = _rows(st, [i for i in extra_ids if i not in info])
    info.update(extra)
    for sid in sa:
        for nid, edge, _d in hops.get(sid) or []:
            if (info.get(nid) or {}).get("kind") in CONTRACT_KINDS:
                contracts_a[nid].add(sid)
    for sid in sb:
        for nid, edge, _d in hops.get(sid) or []:
            if (info.get(nid) or {}).get("kind") in CONTRACT_KINDS:
                contracts_b[nid].add(sid)
    for cid in sorted(set(contracts_a) & set(contracts_b)):
        for left in sorted(contracts_a[cid]):
            for right in sorted(contracts_b[cid]):
                if left == right:
                    continue
                if left in sa and right in sb and left not in sb and right not in sa:
                    add("shared_contract", left, right, "CONTRACT", via=cid)
    hits.sort(key=lambda r: (r["kind"], r["left"]["id"], r["right"]["id"], r.get("via", {}).get("id") or ""))
    return hits


def _benign_same_file(a: dict, b: dict, direct: list[dict], hops_rows: list[dict]) -> list[dict]:
    """Same file, no shared symbol, and no 1-hop pair whose symbols live in that file."""
    files_a = {f["path"] for f in a["files"]}
    files_b = {f["path"] for f in b["files"]}
    shared_files = sorted(files_a & files_b)
    if not shared_files:
        return []
    collide_ids = {d["id"] for d in direct}
    hop_ids = set()
    for row in hops_rows:
        hop_ids.add(row["left"]["id"])
        hop_ids.add(row["right"]["id"])
        if row.get("via"):
            hop_ids.add(row["via"]["id"])
    out = []
    a_by_file = defaultdict(list)
    b_by_file = defaultdict(list)
    for s in a["symbols"]:
        if s.get("file"):
            a_by_file[s["file"]].append(s)
    for s in b["symbols"]:
        if s.get("file"):
            b_by_file[s["file"]].append(s)
    for path in shared_files:
        left = a_by_file.get(path) or []
        right = b_by_file.get(path) or []
        ids_l = {s["id"] for s in left}
        ids_r = {s["id"] for s in right}
        if ids_l & ids_r:
            continue
        if (ids_l | ids_r) & (collide_ids | hop_ids):
            # a 1-hop or direct hit already covers this file's symbols
            if (ids_l & hop_ids) or (ids_r & hop_ids) or (ids_l & collide_ids) or (ids_r & collide_ids):
                continue
        if not left and not right:
            # both touched the file but no graph symbol mapped: still report as same-file
            out.append({
                "file": path,
                "branches": [a["name"], b["name"]],
                "left": [],
                "right": [],
            })
            continue
        out.append({
            "file": path,
            "branches": [a["name"], b["name"]],
            "left": left,
            "right": right,
        })
    return out


def _foundational(mapped: dict[str, dict], hops: dict) -> dict[str, int]:
    """How many other-branch symbols call a symbol this branch modified."""
    scores = {name: 0 for name in mapped}
    owners: dict[str, set[str]] = defaultdict(set)
    for name, row in mapped.items():
        for sid in row["symbol_ids"]:
            owners[sid].add(name)
    for name, row in mapped.items():
        for sid in row["symbol_ids"]:
            for nid, _edge, direction in hops.get(sid) or []:
                # outgoing from a modified symbol reaches a callee; incoming is a caller
                if direction != "in":
                    continue
                for other in owners.get(nid) or []:
                    if other != name:
                        scores[name] += 1
    return scores


def merge_order(mapped: dict[str, dict], hops: dict, collisions: set[tuple[str, str]]) -> list[str]:
    """Non-overlapping, foundational and smaller branches first. Deterministic."""
    names = list(mapped)
    collide_n = {n: 0 for n in names}
    for a, b in collisions:
        collide_n[a] = collide_n.get(a, 0) + 1
        collide_n[b] = collide_n.get(b, 0) + 1
    found = _foundational(mapped, hops)
    precede: dict[str, set[str]] = {n: set() for n in names}  # n must come after these
    owners: dict[str, set[str]] = defaultdict(set)
    for name, row in mapped.items():
        for sid in row["symbol_ids"]:
            owners[sid].add(name)
    for name, row in mapped.items():
        for sid in row["symbol_ids"]:
            for nid, _edge, direction in hops.get(sid) or []:
                if direction != "out":
                    continue
                for other in owners.get(nid) or []:
                    if other != name:
                        precede[name].add(other)  # callee branch `other` before caller `name`

    remaining = set(names)
    order = []
    while remaining:
        ready = [n for n in remaining if not (precede[n] & remaining)]
        if not ready:
            ready = list(remaining)
        ready.sort(key=lambda n: (
            collide_n.get(n, 0),
            -found.get(n, 0),
            mapped[n]["symbol_count"],
            mapped[n]["file_count"],
            n,
        ))
        pick = ready[0]
        order.append(pick)
        remaining.remove(pick)
    return order


def overlap(st, *, root: str | None = None, branches: list[str] | None = None,
            base: str | None = None, all_branches: bool = False,
            pattern: str | None = None) -> dict:
    """Compare branches at symbol level. Raises ValueError on bad git input."""
    root = str(Path(root or (st.meta() or {}).get("root") or ".").resolve())
    try:
        _git(root, ["rev-parse", "--is-inside-work-tree"])
    except ValueError as ex:
        raise ValueError(f"{root} is not a git checkout") from ex
    base_ref = resolve_base(root, base)
    names = resolve_branches(root, branches, base=base_ref, all_branches=all_branches, pattern=pattern)
    mapped = {name: map_branch(st, root, base_ref, name) for name in names}
    all_ids = []
    for row in mapped.values():
        all_ids.extend(row["symbol_ids"])
    info = _rows(st, list(dict.fromkeys(all_ids)))
    hops = _hop_index(st, list(info))

    pairs = []
    direct_all, hop_all, benign_all = [], [], []
    collisions: set[tuple[str, str]] = set()
    ordered_names = sorted(mapped)
    for i, left in enumerate(ordered_names):
        for right in ordered_names[i + 1:]:
            a, b = mapped[left], mapped[right]
            direct = _direct(a, b, info)
            hop_rows = _one_hop(st, a, b, hops, info)
            # drop 1-hop rows that are already a direct symbol hit on both ends
            shared = {d["id"] for d in direct}
            hop_rows = [h for h in hop_rows if not (h["left"]["id"] in shared and h["right"]["id"] in shared)]
            benign = _benign_same_file(a, b, direct, hop_rows)
            kind = "none"
            if direct:
                kind = "direct"
            elif hop_rows:
                kind = "1-hop"
            elif benign:
                kind = "same-file"
            pair = {
                "branches": [left, right],
                "kind": kind,
                "direct": direct,
                "one_hop": hop_rows,
                "same_file": benign,
                "retest": bool(direct or hop_rows),
            }
            pairs.append(pair)
            direct_all.extend(direct)
            hop_all.extend(hop_rows)
            benign_all.extend(benign)
            if pair["retest"]:
                collisions.add(_pair_key(left, right))

    order = merge_order(mapped, hops, collisions)
    retest = [{"branches": list(p), "reason": next(
        (x["kind"] for x in pairs if set(x["branches"]) == set(p)), "overlap"
    )} for p in sorted(collisions)]
    return {
        "base": base_ref,
        "branches": [mapped[n] for n in names],
        "pairs": pairs,
        "direct": direct_all,
        "one_hop": hop_all,
        "same_file": benign_all,
        "merge_order": order,
        "retest_together": retest,
        "counts": {
            "branches": len(names),
            "direct": len(direct_all),
            "one_hop": len(hop_all),
            "same_file": len(benign_all),
            "retest": len(retest),
        },
    }


def _fmt_sym(row: dict) -> str:
    loc = f"{row.get('file') or '?'}:{row.get('line') or '?'}"
    name = row.get("fqn") or row.get("name") or row.get("id")
    return f"{name}  {row.get('kind') or '?'}  {loc}"


def render(res: dict) -> str:
    lines = [
        "# overlap",
        f"base: {res.get('base')}",
        "branches: " + ", ".join(b["name"] for b in res.get("branches") or []),
    ]
    counts = res.get("counts") or {}
    lines.append(
        f"direct={counts.get('direct', 0)}  1-hop={counts.get('one_hop', 0)}  "
        f"same-file={counts.get('same_file', 0)}  retest={counts.get('retest', 0)}"
    )
    lines.append("")
    lines.append("## branches")
    for br in res.get("branches") or []:
        mb = (br.get("merge_base") or "")[:8]
        lines.append(
            f"{br['name']}  files={br.get('file_count', 0)}  symbols={br.get('symbol_count', 0)}  "
            f"merge-base={mb or '-'}"
        )
        for sym in br.get("symbols") or []:
            lines.append(f"  {_fmt_sym(sym)}")
        if not br.get("symbols"):
            for fr in br.get("files") or []:
                lines.append(f"  {fr['path']}  ({fr.get('status') or 'M'})")
    lines.append("")
    lines.append("## direct")
    direct = res.get("direct") or []
    if not direct:
        lines.append("(none)")
    for row in direct:
        pair = " × ".join(row.get("branches") or [])
        lines.append(f"{pair}  {_fmt_sym(row)}")
    lines.append("")
    lines.append("## 1-hop")
    hops = res.get("one_hop") or []
    if not hops:
        lines.append("(none)")
    for row in hops:
        pair = " × ".join(row.get("branches") or [])
        via = f"  via {_fmt_sym(row['via'])}" if row.get("via") else ""
        lines.append(
            f"{pair}  {row.get('kind')}  {row.get('edge')}  "
            f"{_fmt_sym(row['left'])}  ->  {_fmt_sym(row['right'])}{via}"
        )
    lines.append("")
    lines.append("## same-file (benign)")
    benign = res.get("same_file") or []
    if not benign:
        lines.append("(none)")
    for row in benign:
        pair = " × ".join(row.get("branches") or [])
        left = ", ".join(s.get("name") or s.get("id") for s in row.get("left") or []) or "-"
        right = ", ".join(s.get("name") or s.get("id") for s in row.get("right") or []) or "-"
        lines.append(f"{pair}  {row['file']}  {left}  |  {right}")
    lines.append("")
    lines.append("## merge order")
    for i, name in enumerate(res.get("merge_order") or [], 1):
        lines.append(f"{i}. {name}")
    retest = res.get("retest_together") or []
    if retest:
        lines.append("retest together:")
        for row in retest:
            lines.append(f"  {' × '.join(row['branches'])}  ({row.get('reason')})")
    else:
        lines.append("retest together: (none)")
    return "\n".join(lines)


def to_json(res: dict) -> str:
    return json.dumps(res, indent=1, default=str)


def format_result(res: dict, fmt: str = "text") -> str:
    if (fmt or "text") == "json":
        return to_json(res)
    return render(res)
