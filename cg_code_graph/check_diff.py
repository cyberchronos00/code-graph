"""Structural diff gate for `cg check --diff` / `--since`.

High-signal, low-noise checks over a git change: unupdated callers after a
signature or rename, dangling references, newly dead exports, cross-layer
contract drift, new dependency cycles, `.cg.yaml` import boundaries, and
modified production logic with no covering test. Existing `cg check` (no
`--diff` / `--since`) stays on the overlay + diff-impact path in `check.py`.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from .core.store import GraphStore

SARIF_SCHEMA = "https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/schemas/sarif-schema-2.1.0.json"

SEVERITIES = ("error", "warning", "info")
FAIL_ON = ("error", "warning", "none")
FORMATS = ("text", "json", "sarif")
SEV_RANK = {"error": 3, "warning": 2, "info": 1}

RULES = {
    "signature_mismatch": {
        "severity": "error",
        "title": "Unupdated caller after a signature or rename",
        "help": "A function or method signature changed and a caller still uses the old arity or name.",
    },
    "dangling_reference": {
        "severity": "error",
        "title": "Dangling reference",
        "help": "A caller or importer still names a symbol the diff removed or renamed.",
    },
    "dead_export": {
        "severity": "warning",
        "title": "Newly orphaned export",
        "help": "A public symbol lost every remaining consumer because of this diff.",
    },
    "contract_mismatch": {
        "severity": "error",
        "title": "Cross-layer contract mismatch",
        "help": "A route, API, event or DTO changed and a consumer still uses the old contract.",
    },
    "dependency_cycle": {
        "severity": "error",
        "title": "New dependency cycle",
        "help": "The diff introduced a cycle among modules or files that include a changed file.",
    },
    "forbidden_import": {
        "severity": "error",
        "title": "Forbidden import",
        "help": "A changed file crosses a `.cg.yaml` boundary / forbidden_imports rule.",
    },
    "untested_change": {
        "severity": "warning",
        "title": "Modified logic with no covering test",
        "help": "A production function or method changed and `tests-for` maps no covering test.",
    },
    "enum_catch_all": {
        "severity": "warning",
        "title": "New enum or union case hits a catch-all branch",
        "help": "The diff added an enum, sealed-type or union case and a switch / when / match site "
                "does not handle it explicitly (it falls into default / else / _ or is missing).",
    },
    "missing_i18n_key": {
        "severity": "error",
        "title": "Reference to a missing localization key",
        "help": "A changed file looks up an i18n / resource key that is not defined in the default locale.",
    },
    "removed_i18n_key": {
        "severity": "error",
        "title": "Removed localization key still referenced",
        "help": "A locale / resource key was removed and code still looks it up.",
    },
    "orphaned_i18n_key": {
        "severity": "warning",
        "title": "Localization key is now unreferenced",
        "help": "The last code reference to a defined locale / resource key was removed.",
    },
}

FUNC_KINDS = frozenset({"function", "method"})
CONTRACT_KINDS = frozenset({"route", "http", "endpoint", "event", "message", "job", "channel"})
CONSUMER_EDGES = (
    "HTTP_CALLS", "MATCHES_ROUTE", "SENDS_TO", "LISTENS_FOR", "DISPATCHES",
    "MATCHES_ENDPOINT", "USES_SCHEMA", "ROUTES_TO", "HANDLED_BY",
)
DEP_EDGES = ("IMPORTS", "CALLS", "INCLUDES")
INCOMING_EDGES = (
    "CALLS", "REFERENCES", "REFERENCES_FN", "INSTANTIATES", "HTTP_CALLS",
    "ROUTES_TO", "READS_PROP", "USES_TYPE", "IMPORTS",
)
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)(/|$)|(^|/)test_[^/]+\.py$|_test\.(py|go|rs)$|\.test\.[jt]sx?$")
SKIP_EXPORT = re.compile(r"^(__\w+__|_.*|main)$")
SHOW = 20


class DiffCheckError(ValueError):
    pass


def _git(root, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), "-c", "core.quotepath=false", *args],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise DiffCheckError((proc.stderr or proc.stdout or "git failed").strip())
    return proc.stdout


def _rev_ok(root, ref: str) -> bool:
    try:
        _git(root, ["rev-parse", "--verify", "--quiet", ref])
        return True
    except DiffCheckError:
        return False


def _norm(path: str | None) -> str:
    return (path or "").replace("\\", "/")


def _is_test_path(path: str | None) -> bool:
    return bool(path and TEST_PATH.search(_norm(path)))


def _match_glob(path: str, glob: str) -> bool:
    p, g = _norm(path), _norm(glob).lstrip("./")
    if not p or not g:
        return False
    if fnmatch.fnmatch(p, g) or fnmatch.fnmatch(p, g.rstrip("/") + "/*"):
        return True
    if g.endswith("/**"):
        prefix = g[:-3]
        return p == prefix or p.startswith(prefix + "/")
    return False


def _attrs(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}") or {}
    except (TypeError, ValueError):
        return {}


def _fingerprint(rule: str, file: str | None, line, message: str) -> str:
    blob = f"{rule}|{file or ''}|{line or 0}|{message}"
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _finding(rule: str, message: str, *, file=None, line=None, symbol=None,
             severity: str | None = None, related=None, extra=None) -> dict:
    sev = severity or RULES[rule]["severity"]
    row = {
        "rule": rule,
        "severity": sev,
        "message": message,
        "file": _norm(file) or None,
        "line": int(line) if line else None,
        "symbol": symbol,
        "fingerprint": _fingerprint(rule, file, line, message),
    }
    if related:
        row["related"] = related
    if extra:
        row.update(extra)
    return row


# --------------------------------------------------------------------------- file contents / signatures

def file_at(root, spec: str | None, path: str) -> str | None:
    """Source of `path` at `spec`: None / '' / worktree = disk, `staged` = index, else a git revision."""
    rel = _norm(path)
    raw = (spec or "").strip()
    if raw in ("", "worktree", "working-tree", "working_tree", "HEAD-worktree"):
        p = Path(root) / rel
        try:
            return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        except OSError:
            return None
    if raw in ("staged", "cached", "--cached", "--staged"):
        try:
            return _git(root, ["show", f":{rel}"])
        except DiffCheckError:
            return None
    try:
        return _git(root, ["show", f"{raw}:{rel}"])
    except DiffCheckError:
        return None


def _split_top(inner: str) -> list[str]:
    parts, buf, depth, quote = [], [], 0, None
    i = 0
    while i < len(inner):
        ch = inner[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(inner):
                buf.append(inner[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            buf.append(ch)
        elif ch in "([{<":
            depth += 1
            buf.append(ch)
        elif ch in ")]}>":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_params(src: str | None, line: int | None, name: str | None) -> list[dict] | None:
    """Parameter list at a declaration. None when the signature cannot be read."""
    if not src or not line:
        return None
    lines = src.splitlines()
    chunk = "\n".join(lines[max(0, line - 1): min(len(lines), line + 8)])
    i = chunk.find(name or "") if name else -1
    j = chunk.find("(", i if i >= 0 else 0)
    if j < 0:
        return None
    depth, k, quote = 0, j, None
    while k < len(chunk):
        ch = chunk[k]
        if quote:
            if ch == "\\" and k + 1 < len(chunk):
                k += 2
                continue
            if ch == quote:
                quote = None
            k += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
        elif ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
            if depth == 0:
                break
        k += 1
    else:
        return None
    inner = chunk[j + 1:k]
    out = []
    for part in _split_top(inner):
        raw = part.strip()
        if not raw or raw in ("/", "*"):
            continue
        variadic = raw.startswith("*") or raw.startswith("...") or raw.endswith("...")
        has_default = (not variadic) and ("=" in raw.split(":")[0] or re.search(r"=\s*", raw) is not None)
        m = (re.search(r"\$([A-Za-z_]\w*)", raw)
             or re.match(r"(?:\.\.\.|[*&]+)?\s*(?:readonly\s+|public\s+|private\s+|protected\s+)*\{?\s*([A-Za-z_$][\w$]*)", raw))
        pname = m.group(1) if m else raw
        if pname in ("self", "this", "cls"):
            continue
        out.append({"name": pname, "default": bool(has_default), "variadic": bool(variadic), "raw": raw})
    return out


def parse_call(src: str | None, line: int | None, name: str | None) -> dict | None:
    """Positional / keyword arguments of a call to `name` at `line`. None when unread."""
    if not src or not line or not name:
        return None
    lines = src.splitlines()
    if not (1 <= line <= len(lines)):
        return None
    chunk = "\n".join(lines[line - 1: min(len(lines), line + 6)])
    m = re.search(r"(?<![\w$])" + re.escape(name) + r"\s*\(", chunk)
    if not m:
        return None
    j = m.end() - 1
    depth, k, quote = 0, j, None
    while k < len(chunk):
        ch = chunk[k]
        if quote:
            if ch == "\\" and k + 1 < len(chunk):
                k += 2
                continue
            if ch == quote:
                quote = None
            k += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                break
        k += 1
    else:
        return None
    inner = chunk[j + 1:k]
    positional, keywords, star = 0, [], False
    for part in _split_top(inner):
        if not part:
            continue
        if part.startswith("*") or part.startswith("..."):
            star = True
            continue
        km = re.match(r"^([A-Za-z_$][\w$]*)\s*=(?!=)", part)
        if km:
            keywords.append(km.group(1))
        else:
            positional += 1
    return {"positional": positional, "keywords": keywords, "star": star}


def _arity(params: list[dict]) -> tuple[int, int | None]:
    required = sum(1 for p in params if not p["default"] and not p["variadic"])
    if any(p["variadic"] for p in params):
        return required, None
    return required, len(params)


def call_matches(params: list[dict], call: dict) -> bool:
    if call.get("star"):
        return True
    required, maximum = _arity(params)
    names = [p["name"] for p in params if not p["variadic"]]
    npos = call["positional"]
    kws = call["keywords"]
    if npos > len(names) and maximum is not None:
        return False
    filled = set(names[:npos])
    known_kw = 0
    for kw in kws:
        if kw in names:
            filled.add(kw)
            known_kw += 1
        elif maximum is None:
            continue
        else:
            return False
    needed = {p["name"] for p in params if not p["default"] and not p["variadic"]}
    if maximum is not None and npos + known_kw > maximum:
        return False
    return needed <= filled


def _sig_changed(old: list[dict] | None, new: list[dict] | None) -> bool:
    if old is None or new is None:
        return False
    if [p["name"] for p in old] != [p["name"] for p in new]:
        return True
    return _arity(old) != _arity(new)


# --------------------------------------------------------------------------- graph helpers

def _nodes(st) -> dict[str, dict]:
    out = {}
    for r in st.q("SELECT id, kind, name, fqn, file, line, end_line, module, entry_kind, attrs, lang FROM nodes"):
        out[r["id"]] = dict(r)
    return out


def _edges(st, kinds: tuple[str, ...] | None = None) -> list[dict]:
    if kinds:
        q = ",".join("?" * len(kinds))
        rows = st.q(f"SELECT src, dst, kind, file, line, attrs FROM edges WHERE kind IN ({q})", list(kinds))
    else:
        rows = st.q("SELECT src, dst, kind, file, line, attrs FROM edges")
    return [dict(r) for r in rows]


def _nodes_in_files(nodes: dict[str, dict], files: set[str]) -> list[dict]:
    return [n for n in nodes.values() if _norm(n.get("file")) in files]


def _callers_of(edges: list[dict], dst: str, kind: str = "CALLS") -> list[dict]:
    return [e for e in edges if e["kind"] == kind and e["dst"] == dst]


def _file_of(nodes: dict[str, dict], nid: str, edge: dict | None = None) -> str | None:
    if edge and edge.get("file"):
        return _norm(edge["file"])
    n = nodes.get(nid) or {}
    return _norm(n.get("file")) or None


# --------------------------------------------------------------------------- change range

def resolve_range(root, *, diff: str | None, since: str | None) -> dict:
    """Base / head specs and a label for the requested --diff / --since inputs."""
    if since and not _rev_ok(root, since):
        raise DiffCheckError(f"unknown revision {since!r}")
    raw = None if diff is None else str(diff).strip()
    if since and raw is None:
        return {"base": since, "head": "", "head_rev": None, "label": since, "diff": None, "since": since}
    if raw is None:
        raw = ""
    if raw in ("", "worktree", "working-tree", "working_tree"):
        base = since or "HEAD"
        return {"base": base, "head": "", "head_rev": None, "label": raw or (since or "HEAD"),
                "diff": raw, "since": since}
    if raw in ("staged", "cached", "--cached", "--staged"):
        return {"base": since or "HEAD", "head": "staged", "head_rev": None, "label": "staged",
                "diff": raw, "since": since}
    if ".." in raw:
        left, right = raw.split("..", 1)
        right = right.lstrip(".")
        left = left or "HEAD"
        right = right or "HEAD"
        if not _rev_ok(root, left):
            raise DiffCheckError(f"unknown revision {left!r}")
        if right != "HEAD" and not _rev_ok(root, right):
            raise DiffCheckError(f"unknown revision {right!r}")
        head_rev = None if right == "HEAD" else right
        return {"base": since or left, "head": right, "head_rev": head_rev, "label": raw,
                "diff": raw, "since": since}
    if not _rev_ok(root, raw):
        raise DiffCheckError(f"unknown revision {raw!r}")
    return {"base": since or raw, "head": "", "head_rev": None, "label": raw, "diff": raw, "since": since}


def _base_file(root, rng: dict, path: str, status: str, old_path: str | None) -> str | None:
    if status == "A":
        return None
    return file_at(root, rng["base"], old_path or path)


def _head_file(root, rng: dict, path: str, status: str) -> str | None:
    if status == "D":
        return None
    return file_at(root, rng["head"], path)


# --------------------------------------------------------------------------- overlay

def _open_head(db: str, root: str, head_rev: str | None):
    from .overlay import OverlayError, build
    notes = []
    ov = None
    st = GraphStore(db)
    query = st
    try:
        ov = build(db, root, head_rev, quiet=True)
        query = GraphStore(ov["db"])
    except OverlayError as ex:
        notes.append(f"overlay failed ({ex}); checking against the graph without it")
    except Exception as ex:  # noqa: BLE001
        notes.append(f"overlay failed ({type(ex).__name__}: {ex}); checking against the graph without it")
    return st, query, ov, notes


def _maybe_refresh(db: str, root: str, enabled: bool) -> str | None:
    from .freshness import auto_refresh_enabled, inspect
    if not auto_refresh_enabled(enabled, root):
        return None
    try:
        report = inspect(db, root)
        if report.get("status") != "stale":
            return None
        from .incremental import update as incremental_update
        incremental_update(root or ".", db)
        return "auto-refresh: incremental re-index"
    except Exception as ex:  # noqa: BLE001
        return f"auto-refresh skipped ({ex})"


# --------------------------------------------------------------------------- detectors

def _changed_paths(changes: list[dict]) -> set[str]:
    out = set()
    for ch in changes:
        if ch.get("path"):
            out.add(_norm(ch["path"]))
        if ch.get("old_path"):
            out.add(_norm(ch["old_path"]))
    return out


def check_signatures(root, rng, changes, base_nodes, head_nodes, base_edges, head_edges,
                     base_src, head_src) -> list[dict]:
    findings = []
    changed = _changed_paths(changes)
    head_by_key = {}
    for n in head_nodes.values():
        if n.get("kind") in FUNC_KINDS and n.get("file"):
            head_by_key[(_norm(n["file"]), n.get("name"), n.get("kind"))] = n

    base_funcs = [n for n in base_nodes.values()
                  if n.get("kind") in FUNC_KINDS and _norm(n.get("file")) in changed]
    for old in base_funcs:
        path = _norm(old.get("file"))
        name = old.get("name")
        new = head_by_key.get((path, name, old.get("kind")))
        # rename / delete: same file, name gone
        if new is None:
            # maybe renamed: look for a same-kind function on the head file with a different name
            # that kept callers — handled as dangling if callers still use the old name
            callers = _callers_of(base_edges, old["id"])
            for e in callers:
                cfile = _file_of(base_nodes, e["src"], e)
                src = head_src.get(cfile) if cfile else None
                if src is None and cfile:
                    src = file_at(root, rng["head"], cfile)
                    head_src[cfile] = src
                call = parse_call(src, e.get("line"), name) if src else None
                still = bool(call) or (src is not None and name and re.search(
                    r"(?<![\w$])" + re.escape(name) + r"\s*\(", src))
                if still:
                    findings.append(_finding(
                        "dangling_reference",
                        f"caller still references removed or renamed {old.get('kind')} {name}",
                        file=cfile, line=e.get("line"), symbol=old.get("fqn") or old["id"],
                        related=[{"file": path, "name": name}],
                    ))
            continue

        old_params = parse_params(base_src.get(path) or _base_file(root, rng, path, "M", None),
                                  old.get("line"), name)
        new_params = parse_params(head_src.get(path) or _head_file(root, rng, path, "M"),
                                  new.get("line"), name)
        if not _sig_changed(old_params, new_params):
            continue
        callers = _callers_of(head_edges, new["id"]) or _callers_of(base_edges, old["id"])
        seen = set()
        for e in callers:
            key = (e.get("src"), e.get("file"), e.get("line"))
            if key in seen:
                continue
            seen.add(key)
            cfile = _norm(e.get("file")) or _file_of(head_nodes, e["src"], e)
            src = head_src.get(cfile)
            if src is None and cfile:
                src = file_at(root, rng["head"], cfile)
                head_src[cfile] = src
            call = parse_call(src, e.get("line"), name)
            if call is None or new_params is None:
                continue
            if not call_matches(new_params, call):
                req, mx = _arity(new_params)
                findings.append(_finding(
                    "signature_mismatch",
                    f"caller of {name} passes {call['positional']} arg(s); "
                    f"signature now requires {req}"
                    + (f"..{mx}" if mx is not None else "+"),
                    file=cfile, line=e.get("line"), symbol=new.get("fqn") or new["id"],
                    related=[{"file": path, "line": new.get("line"), "name": name}],
                ))
    return findings


def check_dead_exports(changes, base_nodes, head_nodes, base_edges, head_edges) -> list[dict]:
    findings = []
    changed = _changed_paths(changes)
    incoming_base = defaultdict(list)
    incoming_head = defaultdict(list)
    for e in base_edges:
        if e["kind"] in INCOMING_EDGES:
            incoming_base[e["dst"]].append(e)
    for e in head_edges:
        if e["kind"] in INCOMING_EDGES:
            incoming_head[e["dst"]].append(e)

    def live_consumers(edges, nodes, dst_id):
        out = []
        for e in edges:
            src = nodes.get(e["src"]) or {}
            if src.get("kind") in ("module",) and e["kind"] == "IMPORTS":
                # module import of another module is not a symbol consumer
                continue
            sfile = _norm(src.get("file") or e.get("file"))
            if sfile and _is_test_path(sfile):
                continue
            out.append(e)
        return out

    for n in head_nodes.values():
        if n.get("kind") not in FUNC_KINDS | {"class"}:
            continue
        path = _norm(n.get("file"))
        name = n.get("name") or ""
        if not path or _is_test_path(path) or SKIP_EXPORT.match(name):
            continue
        if n.get("entry_kind"):
            continue
        base = None
        for b in base_nodes.values():
            if b.get("kind") == n.get("kind") and b.get("name") == name and _norm(b.get("file")) == path:
                base = b
                break
        if base is None:
            continue
        had = live_consumers(incoming_base.get(base["id"], []), base_nodes, base["id"])
        now = live_consumers(incoming_head.get(n["id"], []), head_nodes, n["id"])
        if not had or now:
            continue
        # only when a former consumer (or this file) is in the diff
        consumer_files = {_file_of(base_nodes, e["src"], e) for e in had}
        if path not in changed and not (consumer_files & changed):
            continue
        findings.append(_finding(
            "dead_export",
            f"exported {n.get('kind')} {name} has no remaining consumers after this diff",
            file=path, line=n.get("line"), symbol=n.get("fqn") or n["id"],
        ))
    return findings


def check_contracts(root, rng, changes, base_nodes, head_nodes, base_edges, head_edges,
                    head_src) -> list[dict]:
    findings = []
    changed = _changed_paths(changes)

    def by_handler(nodes, edges):
        """route/event id -> handler function id via ROUTES_TO / HANDLED_BY / LISTENED_BY."""
        out = {}
        for e in edges:
            if e["kind"] in ("ROUTES_TO", "HANDLED_BY", "LISTENED_BY"):
                src = nodes.get(e["src"])
                if src and src.get("kind") in CONTRACT_KINDS:
                    out[e["src"]] = e["dst"]
        return out

    base_h = by_handler(base_nodes, base_edges)
    head_h = by_handler(head_nodes, head_edges)
    head_by_handler = {hid: rid for rid, hid in head_h.items()}

    # Route / endpoint identity drift: same handler, different contract id/name
    for rid, hid in base_h.items():
        route = base_nodes.get(rid) or {}
        if _norm(route.get("file")) not in changed and _norm((base_nodes.get(hid) or {}).get("file")) not in changed:
            continue
        handler = head_nodes.get(hid) or base_nodes.get(hid)
        # handler id may change if the file was re-extracted; match by file+name
        new_rid = None
        if hid in head_by_handler:
            new_rid = head_by_handler[hid]
        else:
            h = base_nodes.get(hid) or {}
            for nid, node in head_nodes.items():
                if node.get("kind") in FUNC_KINDS and node.get("name") == h.get("name") \
                        and _norm(node.get("file")) == _norm(h.get("file")):
                    new_rid = head_by_handler.get(nid)
                    break
        new_route = head_nodes.get(new_rid) if new_rid else None
        old_name = route.get("name") or rid
        new_name = (new_route or {}).get("name")
        if new_route and new_name == old_name:
            continue
        # consumers of the old contract
        consumers = [e for e in base_edges if e["dst"] in (rid, f"http:{old_name}")
                     or (e["kind"] in CONSUMER_EDGES and (base_nodes.get(e["dst"]) or {}).get("name") == old_name)]
        # also HTTP_CALLS to http:<name>
        http_id = f"http:{old_name}" if not str(old_name).startswith("http:") else old_name
        consumers += [e for e in base_edges if e["dst"] == http_id or e["dst"] == rid]
        seen = set()
        for e in consumers:
            if e["kind"] not in CONSUMER_EDGES and e["kind"] != "HTTP_CALLS":
                continue
            cfile = _file_of(base_nodes, e["src"], e)
            key = (cfile, e.get("line"), e["src"])
            if key in seen:
                continue
            seen.add(key)
            src = head_src.get(cfile) if cfile else None
            if src is None and cfile:
                src = file_at(root, rng["head"], cfile)
                head_src[cfile] = src
            token = (old_name or "").split(" ", 1)[-1]  # path or event name
            still = bool(src and token and token in src)
            updated = bool(src and new_name and (new_name.split(" ", 1)[-1] in src))
            if still and not updated:
                findings.append(_finding(
                    "contract_mismatch",
                    f"consumer still uses {old_name}"
                    + (f"; contract is now {new_name}" if new_name else "; contract was removed"),
                    file=cfile, line=e.get("line"),
                    symbol=old_name,
                    related=[{"file": route.get("file"), "line": route.get("line"), "name": old_name}],
                ))

    # DTO / class field drift
    base_fields = {( _norm(n.get("file")), n.get("fqn") or n["id"]): n
                   for n in base_nodes.values() if n.get("kind") == "field"}
    head_fields = {( _norm(n.get("file")), n.get("fqn") or n["id"]): n
                   for n in head_nodes.values() if n.get("kind") == "field"}
    for key, field in base_fields.items():
        path = key[0]
        if path not in changed:
            continue
        if key in head_fields:
            continue
        # field removed or renamed
        readers = [e for e in base_edges if e["dst"] == field["id"] and e["kind"] in ("READS_PROP", "WRITES_PROP", "ACCESSES_FIELD")]
        fname = field.get("name")
        for e in readers:
            cfile = _file_of(base_nodes, e["src"], e)
            if not cfile or cfile == path:
                continue
            src = head_src.get(cfile)
            if src is None:
                src = file_at(root, rng["head"], cfile)
                head_src[cfile] = src
            if src and fname and re.search(r"(?<![\w$])" + re.escape(fname) + r"\b", src):
                findings.append(_finding(
                    "contract_mismatch",
                    f"consumer still reads removed or renamed field {fname}",
                    file=cfile, line=e.get("line"), symbol=field.get("fqn") or field["id"],
                    related=[{"file": path, "line": field.get("line"), "name": fname}],
                ))
    return findings


_IMPORT_LINE = (
    re.compile(r"^\s*from\s+([\w.]+)\s+import\s+"),
    re.compile(r"^\s*import\s+([\w.]+)"),
    re.compile(r"""(?:from|import)\s+['"]([^'"]+)['"]"""),
    re.compile(r"""require\(\s*['"]([^'"]+)['"]\s*\)"""),
    re.compile(r"""^\s*use\s+([\w:]+)"""),
)


def _module_index(nodes: dict[str, dict]) -> dict[str, str]:
    """Map module / path spellings to a repo-relative file."""
    out: dict[str, str] = {}
    for n in nodes.values():
        f = _norm(n.get("file"))
        if not f:
            continue
        out[f] = f
        stem = f.rsplit(".", 1)[0]
        out[stem] = f
        out[stem.replace("/", ".")] = f
        if n.get("kind") == "module":
            if n.get("name"):
                out[n["name"]] = f
            if n.get("fqn"):
                out[n["fqn"]] = f
        if f.endswith("/__init__.py"):
            pkg = f[: -len("/__init__.py")].replace("/", ".")
            out[pkg] = f
    return out


def _resolve_import(spec: str, index: dict[str, str], src_file: str) -> str | None:
    raw = spec.strip().strip("'\"")
    if not raw or raw.startswith("."):
        # relative: ./x or ../x from src_file
        base = str(Path(src_file).parent)
        cand = _norm(str(Path(base) / raw))
        for suffix in ("", ".py", ".ts", ".js", ".tsx", ".go", ".rs"):
            if cand + suffix in index:
                return index[cand + suffix]
        if cand in index:
            return index[cand]
        return None
    dotted = raw.replace("::", ".").replace("/", ".")
    if dotted in index:
        return index[dotted]
    slash = dotted.replace(".", "/")
    for suffix in (".py", "/__init__.py", ".ts", ".js", ".go", ".rs"):
        if slash + suffix in index:
            return index[slash + suffix]
    return index.get(slash)


def scan_imports(root, rng, changes, nodes) -> list[tuple[str, str, int]]:
    """Import edges read from changed files, used when the overlay did not resolve a new import."""
    index = _module_index(nodes)
    out = []
    for ch in changes:
        path = _norm(ch.get("path"))
        if not path or ch.get("status") == "D":
            continue
        src = file_at(root, rng["head"], path)
        if not src:
            continue
        for i, line in enumerate(src.splitlines(), 1):
            spec = None
            for rx in _IMPORT_LINE:
                m = rx.search(line)
                if m:
                    spec = m.group(1)
                    break
            if not spec:
                continue
            dst = _resolve_import(spec, index, path)
            if dst and dst != path:
                out.append((path, dst, i))
    return out


def _module_graph(nodes, edges, extra: list[tuple[str, str, int]] | None = None) -> dict[str, set[str]]:
    g: dict[str, set[str]] = defaultdict(set)
    files = {_norm(n.get("file")) for n in nodes.values() if n.get("file")}
    for f in files:
        g[f]  # ensure key
    id_file = {nid: _norm(n.get("file")) for nid, n in nodes.items()}
    for e in edges:
        if e["kind"] not in DEP_EDGES:
            continue
        sf, df = id_file.get(e["src"]), id_file.get(e["dst"])
        if sf and df and sf != df:
            g[sf].add(df)
    for sf, df, _line in extra or []:
        if sf and df and sf != df:
            g[sf].add(df)
    return g


def _sccs(graph: dict[str, set[str]]) -> list[frozenset[str]]:
    index = 0
    stack, onstack = [], set()
    indices, low = {}, {}
    out = []

    def strong(v):
        nonlocal index
        indices[v] = low[v] = index
        index += 1
        stack.append(v)
        onstack.add(v)
        for w in graph.get(v, ()):
            if w not in indices:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in onstack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            comp = []
            while True:
                w = stack.pop()
                onstack.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(frozenset(comp))
            elif comp and comp[0] in graph.get(comp[0], ()):
                out.append(frozenset(comp))

    for v in list(graph):
        if v not in indices:
            strong(v)
    return out


def check_cycles(changes, base_nodes, head_nodes, base_edges, head_edges,
                 extra_head: list[tuple[str, str, int]] | None = None) -> list[dict]:
    changed = _changed_paths(changes)
    base_cycles = set(_sccs(_module_graph(base_nodes, base_edges)))
    findings = []
    for comp in _sccs(_module_graph(head_nodes, head_edges, extra_head)):
        if comp in base_cycles:
            continue
        if not (comp & changed):
            continue
        files = sorted(comp)
        findings.append(_finding(
            "dependency_cycle",
            "new dependency cycle: " + " -> ".join(files + [files[0]]),
            file=files[0], line=1, symbol=files[0],
            extra={"cycle": files},
        ))
    return findings


def load_boundaries(root) -> list[dict]:
    from .config import ConfigError, load as load_config
    try:
        cfg = load_config(root) or {}
    except ConfigError as ex:
        raise DiffCheckError(str(ex)) from None
    rules = list(cfg.get("boundaries") or [])
    rules += list(cfg.get("forbidden_imports") or [])
    return rules


def check_boundaries(changes, head_nodes, head_edges, rules: list[dict],
                     extra: list[tuple[str, str, int]] | None = None) -> list[dict]:
    if not rules:
        return []
    changed = _changed_paths(changes)
    id_file = {nid: _norm(n.get("file")) for nid, n in head_nodes.items()}
    pairs = []
    for e in head_edges:
        if e["kind"] not in ("IMPORTS", "CALLS", "INCLUDES"):
            continue
        sf, df = id_file.get(e["src"]), id_file.get(e["dst"])
        if sf and df:
            pairs.append((sf, df, e.get("line")))
    pairs.extend(extra or [])
    findings = []
    seen = set()
    for sf, df, line in pairs:
        if not sf or not df:
            continue
        if sf not in changed and df not in changed:
            continue
        for rule in rules:
            if not _match_glob(sf, rule["from"]):
                continue
            if not _match_glob(df, rule["forbid"]):
                continue
            key = (sf, df, rule["from"], rule["forbid"])
            if key in seen:
                continue
            seen.add(key)
            msg = rule.get("message") or f"{sf} must not import {df} ({rule['from']} forbids {rule['forbid']})"
            findings.append(_finding(
                "forbidden_import", msg,
                file=sf, line=line or 1, symbol=sf,
                severity=rule.get("severity") or "error",
                related=[{"file": df}],
            ))
    return findings


def check_untested(st, changes, root) -> tuple[list[dict], dict]:
    from .tests_for import tests_for
    mapped = tests_for(st, changes=changes, root=root, depth=3)
    findings = []
    for n in mapped.get("uncovered_symbols") or []:
        if n.get("kind") not in FUNC_KINDS:
            continue
        if _is_test_path(n.get("file")):
            continue
        name = n.get("name") or ""
        if SKIP_EXPORT.match(name) and name != "main":
            continue
        findings.append(_finding(
            "untested_change",
            f"modified {n.get('kind')} {name} has no mapped covering test",
            file=n.get("file"), line=n.get("line"), symbol=n.get("fqn") or n.get("id"),
        ))
    summary = {
        "tests": mapped.get("tests") or [],
        "test_files": mapped.get("test_files") or [],
        "runners": mapped.get("runners") or [],
        "commands": mapped.get("commands") or [],
        "uncovered_symbols": mapped.get("uncovered_symbols") or [],
        "stats": mapped.get("stats") or {},
    }
    return findings, summary


def check_enum_branches(root, rng, changes, base_src, head_src) -> list[dict]:
    """New enum / union cases that a branch site does not handle explicitly."""
    from .branches import collect_files, diff_findings

    base_changed, head_changed = {}, {}
    for ch in changes:
        path = _norm(ch.get("path"))
        if not path:
            continue
        if base_src.get(path):
            base_changed[path] = base_src[path]
        if head_src.get(path):
            head_changed[path] = head_src[path]
        old = _norm(ch.get("old_path"))
        if old and base_src.get(path) is None and ch.get("status") == "R":
            src = file_at(root, rng["base"], old)
            if src:
                base_changed[old] = src
    head_all = collect_files(root)
    # Prefer the head revision / staged contents of changed files over the worktree walk.
    for path, src in head_changed.items():
        head_all[path] = src
    rows = diff_findings(root, base_changed, head_changed, head_all)
    findings = []
    for r in rows:
        findings.append(_finding(
            "enum_catch_all",
            r["message"],
            file=r["file"], line=r["line"], symbol=r.get("symbol") or r.get("type"),
            extra={"enum": r["type"], "case": r["case"], "has_catch_all": r["has_catch_all"],
                   "form": r.get("form")},
        ))
    return findings


def _i18n_defined(nodes: dict, key_id: str) -> bool:
    node = nodes.get(key_id) or {}
    attrs = _attrs(node.get("attrs"))
    if attrs.get("missing"):
        return False
    defs = attrs.get("definitions") or []
    return bool(defs)


def _i18n_uses(edges: list[dict], key_id: str) -> list[dict]:
    return [e for e in edges if e.get("kind") == "USES_I18N" and e.get("dst") == key_id]


def check_i18n_keys(root, changes, base_nodes, head_nodes, base_edges, head_edges) -> list[dict]:
    """Missing / removed / newly orphaned localization keys introduced by the diff.

    Silent when the repository has no locale / resource catalogs, so a lone `t('x')` is not a finding.
    """
    from .l10n import catalogs_present, defined_keys, looks_like_i18n_source

    if not catalogs_present(root) and not any(
            (n.get("kind") == "i18n" and (_attrs(n.get("attrs")).get("definitions") or []))
            for n in list(base_nodes.values()) + list(head_nodes.values())):
        return []

    changed = _changed_paths(changes)
    if not any(looks_like_i18n_source(p) for p in changed):
        return []

    defined, _default = defined_keys(root)
    findings = []

    head_uses = [e for e in head_edges if e.get("kind") == "USES_I18N"]
    base_use_slots = {(e.get("file"), e.get("line"), e.get("dst")) for e in base_edges if e.get("kind") == "USES_I18N"}

    for e in head_uses:
        path = _norm(e.get("file"))
        if path not in changed:
            continue
        dst = e.get("dst") or ""
        if not dst.startswith("i18n:"):
            continue
        key = dst.split(":", 1)[1]
        slot = (e.get("file"), e.get("line"), dst)
        is_new = slot not in base_use_slots
        undefined = key not in defined and not _i18n_defined(head_nodes, dst)
        if undefined and (is_new or path in changed):
            findings.append(_finding(
                "missing_i18n_key",
                f"i18n key {key!r} is referenced but not defined in the default locale",
                file=path, line=e.get("line"), symbol=dst,
            ))

    base_keys = {n["id"] for n in base_nodes.values() if n.get("kind") == "i18n"}
    head_keys = {n["id"] for n in head_nodes.values() if n.get("kind") == "i18n"}
    catalog_changed = any(looks_like_i18n_source(p) and (
        p.endswith((".json", ".yaml", ".yml", ".xml", ".strings", ".xcstrings", ".arb", ".php"))
        or "/res/" in f"/{p}" or ".lproj/" in f"/{p}") for p in changed)
    base_uses = [e for e in base_edges if e.get("kind") == "USES_I18N"]

    for kid in sorted(base_keys):
        key = kid.split(":", 1)[1]
        still_defined = key in defined
        # Head overlay can drop the node with the catalog file; disk catalogs are the source of truth.
        refs = [e for e in head_uses if e.get("dst") == kid] or [e for e in base_uses if e.get("dst") == kid]
        if catalog_changed and not still_defined and refs:
            site = refs[0]
            findings.append(_finding(
                "removed_i18n_key",
                f"i18n key {key!r} was removed and is still referenced in code",
                file=_norm(site.get("file")), line=site.get("line"), symbol=kid,
                related=[{"file": _norm((base_nodes.get(kid) or {}).get("file")),
                          "line": (base_nodes.get(kid) or {}).get("line"), "name": key}],
            ))

    for kid in sorted(head_keys | base_keys):
        if kid not in head_nodes and kid not in base_nodes:
            continue
        node = head_nodes.get(kid) or base_nodes.get(kid) or {}
        if node.get("kind") != "i18n":
            continue
        had = _i18n_uses(base_edges, kid)
        now = _i18n_uses(head_edges, kid)
        if not had or now:
            continue
        if not (_i18n_defined(head_nodes, kid) or (kid.split(":", 1)[1] in defined)):
            continue
        consumer_files = {_norm(e.get("file")) for e in had}
        key_file = _norm(node.get("file"))
        if key_file not in changed and not (consumer_files & changed):
            continue
        findings.append(_finding(
            "orphaned_i18n_key",
            f"i18n key {kid.split(':', 1)[1]!r} is defined but no longer referenced in code",
            file=key_file or None, line=node.get("line"), symbol=kid,
        ))
    return findings


# --------------------------------------------------------------------------- run / render

def _blocking(findings: list[dict], fail_on: str) -> list[dict]:
    if fail_on == "none":
        return []
    floor = SEV_RANK[fail_on]
    return [f for f in findings if SEV_RANK.get(f.get("severity"), 0) >= floor]


def run(db: str | None = None, *, root=None, diff: str | None = None, since: str | None = None,
        fail_on: str = "error", auto_refresh: bool = False, scope: str | None = None) -> dict:
    from .verify import find_db
    from .overlay import default_root
    from .tests_for import collect_changes

    if fail_on not in FAIL_ON:
        raise DiffCheckError(f"--fail-on must be one of {', '.join(FAIL_ON)}, got {fail_on!r}")
    db = db or find_db(root)
    if not db:
        raise DiffCheckError("no graph found: give --db (looked for out/graph.db, .codegraph/graph.db, graph.db)")
    if not os.path.isfile(db) or os.path.getsize(db) == 0:
        raise DiffCheckError(f"no graph at {db}: run `cg index` first")

    main_st = GraphStore(db)
    query_st = main_st
    try:
        meta = main_st.meta() or {}
        root = str(root or default_root(meta.get("root")) or os.getcwd())
        if not os.path.isdir(root):
            root = os.getcwd()
        notes = []
        refreshed = _maybe_refresh(db, root, auto_refresh)
        if refreshed:
            notes.append(refreshed)
            main_st.db.close()
            main_st = GraphStore(db)
            query_st = main_st

        rng = resolve_range(root, diff=diff, since=since)
        try:
            if diff is not None and since:
                changes, _label = collect_changes(root, diff=diff, since=since)
            elif since:
                changes, _label = collect_changes(root, since=since)
            elif diff is not None:
                changes, _label = collect_changes(root, diff=diff)
            else:
                changes, _label = collect_changes(root, diff="")
        except ValueError as ex:
            raise DiffCheckError(str(ex)) from None

        globs = [g.strip() for g in (scope or "").split(",") if g.strip()]
        if globs:
            changes = [c for c in changes if any(_match_glob(c.get("path") or "", g) for g in globs)]

        base_st, query_st, ov, ov_notes = _open_head(db, root, rng.get("head_rev"))
        notes.extend(ov_notes)
        # base graph: the pre-overlay DB (indexed snapshot). Head: overlay when it built.
        if query_st is not base_st:
            try:
                main_st.db.close()
            except Exception:  # noqa: BLE001
                pass
            main_st = base_st

        base_nodes, head_nodes = _nodes(base_st), _nodes(query_st)
        base_edges, head_edges = _edges(base_st), _edges(query_st)

        base_src, head_src = {}, {}
        for ch in changes:
            path = _norm(ch.get("path"))
            status = ch.get("status") or "M"
            base_src[path] = _base_file(root, rng, path, status, ch.get("old_path"))
            head_src[path] = _head_file(root, rng, path, status)

        scanned = scan_imports(root, rng, changes, {**base_nodes, **head_nodes})
        findings: list[dict] = []
        findings += check_signatures(root, rng, changes, base_nodes, head_nodes, base_edges, head_edges,
                                     base_src, head_src)
        findings += check_dead_exports(changes, base_nodes, head_nodes, base_edges, head_edges)
        findings += check_contracts(root, rng, changes, base_nodes, head_nodes, base_edges, head_edges, head_src)
        findings += check_cycles(changes, base_nodes, head_nodes, base_edges, head_edges, scanned)
        findings += check_boundaries(changes, head_nodes, head_edges, load_boundaries(root), scanned)
        untested, affected = check_untested(query_st, changes, root)
        findings += untested
        findings += check_enum_branches(root, rng, changes, base_src, head_src)
        findings += check_i18n_keys(root, changes, base_nodes, head_nodes, base_edges, head_edges)

        # stable order
        findings.sort(key=lambda f: (
            -SEV_RANK.get(f.get("severity"), 0), f.get("rule") or "",
            f.get("file") or "", f.get("line") or 0, f.get("message") or "",
        ))
        # de-dupe identical fingerprints
        uniq, seen = [], set()
        for f in findings:
            if f["fingerprint"] in seen:
                continue
            seen.add(f["fingerprint"])
            uniq.append(f)
        findings = uniq

        blocking = _blocking(findings, fail_on)
        counts = {s: sum(1 for f in findings if f.get("severity") == s) for s in SEVERITIES}
        counts["blocking"] = len(blocking)
        counts["findings"] = len(findings)
        ok = not blocking
        files = [{"path": c.get("path"), "status": c.get("status") or "M"} for c in changes]
        return {
            "ok": ok,
            "status": "pass" if ok else "fail",
            "exit_code": 0 if ok else 1,
            "mode": "diff",
            "diff": rng.get("diff"),
            "since": rng.get("since"),
            "base": rng.get("base"),
            "head": rng.get("head") or "working tree",
            "label": rng.get("label"),
            "fail_on": fail_on,
            "scope": scope or None,
            "db": db,
            "root": root,
            "overlay": ({"files": len(ov.get("files") or []), "cached": bool(ov.get("cached"))} if ov else None),
            "notes": notes,
            "counts": counts,
            "files": files,
            "findings": findings,
            "affected_tests": affected,
        }
    finally:
        for st in {id(main_st): main_st, id(query_st): query_st}.values():
            try:
                st.db.close()
            except Exception:  # noqa: BLE001
                pass


def render(res: dict) -> str:
    c = res["counts"]
    lines = [
        f"check: {res['status'].upper()}  diff {res.get('label') or res.get('base')}  "
        f"{len(res.get('files') or [])} files, {c['findings']} findings, {c['blocking']} blocking"
        f"  (fail-on {res.get('fail_on')})"
    ]
    for n in res.get("notes") or []:
        lines.append(f"note: {n}")
    if res.get("files"):
        lines.append("changed files:")
        for f in res["files"][:SHOW]:
            lines.append(f"  {f.get('status', '?')} {f.get('path')}")
        if len(res["files"]) > SHOW:
            lines.append(f"  … {len(res['files']) - SHOW} more")
    by_sev = defaultdict(list)
    for f in res.get("findings") or []:
        by_sev[f.get("severity")].append(f)
    for sev in SEVERITIES:
        rows = by_sev.get(sev) or []
        if not rows:
            continue
        lines.append(f"{sev}:")
        for f in rows[:SHOW]:
            loc = f.get("file") or "?"
            if f.get("line"):
                loc = f"{loc}:{f['line']}"
            lines.append(f"  [{f.get('rule')}] {loc}  {f.get('message')}")
        if len(rows) > SHOW:
            lines.append(f"  … {len(rows) - SHOW} more")
    if not res.get("findings"):
        lines.append("no findings")
    aff = res.get("affected_tests") or {}
    tests = aff.get("tests") or []
    lines.append(f"affected tests: {len(tests)}")
    for t in tests[:SHOW]:
        lines.append(f"  {t.get('file')}::{t.get('name')}  ({t.get('reason')}, hops {t.get('hops')})")
    if len(tests) > SHOW:
        lines.append(f"  … {len(tests) - SHOW} more")
    for cmd in (aff.get("commands") or [])[:5]:
        lines.append(f"  run: {cmd}")
    uncovered = [u for u in (aff.get("uncovered_symbols") or []) if u.get("kind") in FUNC_KINDS]
    if uncovered:
        lines.append(f"uncovered symbols: {len(uncovered)}")
    return "\n".join(lines)


def to_json(res: dict) -> str:
    return json.dumps(res, indent=1, default=str)


def to_sarif(res: dict) -> dict:
    from . import __version__
    names = list(RULES)
    rules = [{
        "id": f"cg.check.{n}",
        "name": n,
        "shortDescription": {"text": RULES[n]["title"]},
        "fullDescription": {"text": RULES[n]["help"]},
        "help": {"text": RULES[n]["help"]},
        "defaultConfiguration": {"level": "note" if RULES[n]["severity"] == "info" else RULES[n]["severity"]},
        "properties": {"tags": ["structural", "diff-gate"]},
    } for n in names]
    level = {"error": "error", "warning": "warning", "info": "note"}
    results = []
    for f in res.get("findings") or []:
        r = {
            "ruleId": f"cg.check.{f['rule']}",
            "ruleIndex": names.index(f["rule"]) if f["rule"] in names else 0,
            "level": level.get(f.get("severity"), "warning"),
            "message": {"text": f.get("message") or f["rule"]},
            "partialFingerprints": {"cg/check/v1": f.get("fingerprint")},
            "properties": {"severity": f.get("severity"), "symbol": f.get("symbol")},
        }
        if f.get("file"):
            r["locations"] = [{"physicalLocation": {
                "artifactLocation": {"uri": f["file"], "uriBaseId": "%SRCROOT%"},
                "region": {"startLine": max(int(f.get("line") or 1), 1)},
            }}]
        results.append(r)
    return {
        "$schema": SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "cg",
                "version": __version__,
                "informationUri": "https://github.com/cyberchronos00/code-graph",
                "rules": rules,
            }},
            "results": results,
        }],
    }
