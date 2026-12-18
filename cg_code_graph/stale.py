"""`cg stale`: the oldest code, ranked by its last real change and labelled from graph signals.

Age: for each symbol (method, function, class, route, component, column, ...) the newest commit that git blame
attributes to its line range, ignoring whitespace (`-w`), commits listed in `.git-blame-ignore-revs` and commits in the
`.cg.yaml` list `stale.ignore_revs`, so reformatting and bulk renames do not make old code look fresh. Blame output is
cached per file blob, so re-runs are fast.

Labels (oldest first within each):
- likely unused: nothing reaches it: no inbound caller, route, frontend API call, job, listener or binding.
- likely left behind: old, while its siblings, callees or callers changed recently.
- likely stable: old, reached by tests, and its callers and callees are quiet too.

Code that looks unused can still run through config, dynamic calls or cron: the lists are candidates to check, not to
delete. On a linked graph the member whose checkout is --root is analysed, with paths relative to it.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import time
from collections import defaultdict
from pathlib import Path

KINDS = ("method", "function", "class", "interface", "trait", "enum", "route", "component", "composable", "column",
         "property", "job", "listener", "command")
SKIP_KINDS = ("module", "file", "test", "directory", "package", "external_class")
_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(Test|Tests|Spec)\.\w+$|\.(test|spec)\.\w+$|(^|/)test_")
LABELS = ("likely unused", "likely left behind", "likely stable", "entry point (old)", "old")
# reachable from outside the repo without an edge in the graph: never "likely unused"
_ENTRY_PATH = re.compile(
    r"(^|/)(app/Http/Controllers|app/Console/Commands|app/Console/Kernel\.php|routes/console\.php|app/Jobs|app/Listeners|"
    r"app/Http/Middleware|app/Policies|app/Providers|app/Observers|app/Mail|app/Notifications|bootstrap/app\.php|"
    r"pages|layouts|middleware|plugins|server/api|server/routes|server/middleware|app/pages|app/layouts|app/middleware|"
    r"app/plugins)(/|$)|(^|/)(__main__|main|cli|manage|artisan)\.\w+$|\.server\.ts$|\.global\.vue$")
_SCRIPTS_CACHE: dict[str, set] = {}


def _pyproject_scripts(root: Path) -> set[str]:
    """Module paths named by [project.scripts] / [project.gui-scripts] / [tool.poetry.scripts] in pyproject.toml."""
    key = str(root)
    if key in _SCRIPTS_CACHE:
        return _SCRIPTS_CACHE[key]
    out: set[str] = set()
    f = root / "pyproject.toml"
    if f.is_file():
        try:
            import tomllib
            d = tomllib.loads(f.read_text())
            for sec in ((d.get("project") or {}).get("scripts"), (d.get("project") or {}).get("gui-scripts"),
                        ((d.get("tool") or {}).get("poetry") or {}).get("scripts")):
                for v in (sec or {}).values():
                    mod = str(v).split(":")[0].strip()
                    if mod:
                        out.add(mod.replace(".", "/"))
        except Exception:  # noqa: BLE001
            pass
    _SCRIPTS_CACHE[key] = out
    return out


def _package_exports(root: Path) -> set[str]:
    """Entry files of package.json main / module / exports / bin."""
    out: set[str] = set()
    f = root / "package.json"
    if not f.is_file():
        return out
    try:
        d = json.loads(f.read_text())
    except Exception:  # noqa: BLE001
        return out

    def walk(x):
        if isinstance(x, str):
            out.add(x.lstrip("./"))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for k in ("main", "module", "exports", "bin"):
        walk(d.get(k))
    return out
CAVEAT = ("note: code that looks unused can still run through config, dynamic calls or cron; "
          "these are candidates to check, not to delete")
RECENT_DAYS = 90
_UNIT = {"d": 1, "w": 7, "m": 30, "y": 365}


class StaleError(ValueError):
    pass


def parse_age(text: str) -> int:
    """`6m`, `2w`, `90d`, `1y` -> days."""
    m = re.fullmatch(r"\s*(\d+)\s*([dwmy]?)\s*", str(text or ""))
    if not m:
        raise StaleError(f"--older-than: expected a number with d, w, m or y (e.g. 6m), got {text!r}")
    return int(m.group(1)) * _UNIT[m.group(2) or "d"]


def _git(root, args, inp: str | None = None) -> str:
    p = subprocess.run(["git", "-C", str(root), *args], input=inp, capture_output=True, text=True)
    if p.returncode != 0:
        raise StaleError((p.stderr or "git failed").strip().splitlines()[0] if p.stderr else "git failed")
    return p.stdout


# ----------------------------------------------------------------------------------------------- blame cache
def _cache_db() -> sqlite3.Connection:
    from .core import cache
    d = cache.subdir("blame", create=True)
    c = sqlite3.connect(d / "blame.sqlite")
    c.execute("CREATE TABLE IF NOT EXISTS blame(key TEXT PRIMARY KEY, lines TEXT)")
    return c


def _ignore_revs(root: Path, extra: list[str]) -> list[str]:
    revs = []
    f = root / ".git-blame-ignore-revs"
    if f.is_file():
        revs += [ln.split("#")[0].strip() for ln in f.read_text().splitlines() if ln.split("#")[0].strip()]
    revs += [str(r).strip() for r in extra or [] if str(r).strip()]
    out = []
    for r in revs:
        sha = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", f"{r}^{{commit}}"],
                             capture_output=True, text=True).stdout.strip()
        if sha:
            out.append(sha)
    return sorted(set(out))


def blame_file(root: Path, rel: str, blob: str, head: str, ignore: list[str], cache_db) -> list[tuple[int, str]]:
    """Per line of `rel` at `head`: (commit time, commit sha). Cached by blob sha and the ignore list."""
    key = hashlib.sha256(f"{blob}|{','.join(ignore)}".encode()).hexdigest()
    row = cache_db.execute("SELECT lines FROM blame WHERE key=?", (key,)).fetchone()
    if row:
        return [tuple(x) for x in json.loads(row[0])]
    args = ["blame", "-w", "--line-porcelain"]
    for sha in ignore:
        args += ["--ignore-rev", sha]
    try:
        out = _git(root, [*args, head, "--", rel])
    except StaleError:
        return []
    lines, cur_t, cur_sha, blank = [], 0, "", []
    for ln in out.splitlines():
        m = re.match(r"^([0-9a-f]{40,64}) \d+ (\d+)", ln)
        if m:
            cur_sha = m.group(1)
        elif ln.startswith("committer-time "):
            cur_t = int(ln.split()[1])
        elif ln.startswith("\t"):
            lines.append((cur_t, cur_sha))
            blank.append(not ln[1:].strip())
    # a blank line added by a reformat must not date the code around it: it takes the age of the nearest code line
    code = [x for x, b in zip(lines, blank) if not b]
    if code:
        for i, b in enumerate(blank):
            if b:
                prev = next((lines[j] for j in range(i - 1, -1, -1) if not blank[j]), None)
                nxt = next((lines[j] for j in range(i + 1, len(lines)) if not blank[j]), None)
                lines[i] = min(x for x in (prev, nxt) if x is not None)
    cache_db.execute("INSERT OR REPLACE INTO blame VALUES (?, ?)", (key, json.dumps(lines)))
    return lines


# ----------------------------------------------------------------------------------------------- graph signals
def _flow_kinds():
    from .diff_impact import FLOW_KINDS
    return FLOW_KINDS


def _member(st, root: Path) -> str:
    meta = st.meta() or {}
    if not meta.get("repos"):
        return ""
    try:
        from .overlay import pick_member
        return pick_member(meta, root) + "/"
    except Exception:  # noqa: BLE001
        return ""


def _module_of(n: dict, prefix: str) -> str:
    if n.get("module"):
        m = n["module"]
        return m[len(prefix):] if prefix and m.startswith(prefix) else m
    f = n.get("file") or ""
    if prefix and f.startswith(prefix):
        f = f[len(prefix):]
    parts = f.split("/")
    return "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if len(parts) > 1 else ".")


def stale(st, db: str, root, *, older_than: str = "6m", kinds: list[str] | None = None, limit: int = 50,
          now: float | None = None, head: str = "HEAD") -> dict:
    from . import query as Q
    root = Path(root).resolve()
    days = parse_age(older_than)
    now = now or time.time()
    try:
        head_sha = _git(root, ["rev-parse", "--verify", f"{head}^{{commit}}"]).strip()
    except StaleError:
        raise StaleError(f"{root} is not a git checkout") from None
    cfg = {}
    try:
        from .config import load as load_config
        cfg = (load_config(root) or {}).get("stale") or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    ignore = _ignore_revs(root, cfg.get("ignore_revs") or [])
    recent_days = int(cfg.get("recent_days") or RECENT_DAYS)
    prefix = _member(st, root)
    want = tuple(kinds) if kinds else None

    rows = [dict(r) for r in st.q("SELECT id, kind, name, file, line, end_line, module, entry_kind FROM nodes "
                                  "WHERE file IS NOT NULL AND line IS NOT NULL")]
    nodes = {}
    for n in rows:
        if n["kind"] in SKIP_KINDS or n["id"].startswith("test:") or n.get("entry_kind") == "test":
            continue
        if _TEST_PATH.search(n["file"] or ""):
            continue
        if prefix and not (n["file"] or "").startswith(prefix):
            continue
        if not prefix and (st.meta() or {}).get("repos"):
            continue
        if want and n["kind"] not in want:
            continue
        if not want and n["kind"] not in KINDS:
            continue
        nodes[n["id"]] = n

    # blobs at head, to key the cache and skip files that are not tracked
    blobs = {}
    for ln in _git(root, ["ls-tree", "-r", "-z", head_sha]).split("\0"):
        if "\t" in ln:
            meta, path = ln.split("\t", 1)
            blobs[path] = meta.split()[2]
    cache_db = _cache_db()
    blamed: dict[str, list] = {}
    out = []
    try:
        for nid, n in nodes.items():
            rel = n["file"][len(prefix):] if prefix else n["file"]
            if rel not in blobs:
                continue
            if rel not in blamed:
                blamed[rel] = blame_file(root, rel, blobs[rel], head_sha, ignore, cache_db)
            bl = blamed[rel]
            a = max(1, int(n["line"]))
            b = int(n["end_line"] or a)
            seg = bl[a - 1:max(a, b)]
            if not seg:
                continue
            t, sha = max(seg)
            out.append({**n, "rel": rel, "time": t, "commit": sha[:8], "age_days": int((now - t) // 86400)})
        cache_db.commit()
    finally:
        cache_db.close()
    age_of = {r["id"]: r["age_days"] for r in out}
    # ages of neighbours that are not candidates themselves (tests, other kinds)
    all_nodes = {n["id"]: n for n in rows}

    tested = set()
    tests_ids = {n["id"] for n in rows if n["kind"] == "test" or n["id"].startswith("test:")
                 or n.get("entry_kind") == "test" or _TEST_PATH.search(n["file"] or "")}
    entries = {n["id"] for n in rows if n.get("entry_kind") and n.get("entry_kind") != "test"}
    flow = tuple(sorted(set(_flow_kinds()) | {"INJECTS", "REFERENCES", "BINDS", "OBSERVED_BY"}))
    q = ",".join("?" * len(flow))
    callers, callees = defaultdict(set), defaultdict(set)
    inbound_any: dict[str, set] = defaultdict(set)
    for e in st.q("SELECT src, dst FROM edges WHERE kind LIKE 'TEST\\_%' ESCAPE '\\'"):
        tested.add(e["dst"])
    for e in st.q(f"SELECT src, dst FROM edges WHERE kind IN ({q})", flow):
        inbound_any[e["dst"]].add(e["src"])
        if e["src"] in tests_ids:
            tested.add(e["dst"])
            continue
        callers[e["dst"]].add(e["src"])
        callees[e["src"]].add(e["dst"])
    members = defaultdict(set)
    owner = {}
    for e in st.q("SELECT src, dst FROM edges WHERE kind='CONTAINS'"):
        members[e["src"]].add(e["dst"])
        owner[e["dst"]] = e["src"]
    for e in st.q("SELECT src, dst FROM edges WHERE kind IN ('ROUTES_TO', 'HANDLED_BY', 'SCHEDULES')"):
        entries.add(e["dst"])
    scripts = _pyproject_scripts(root)
    pkg_entries = _package_exports(root)

    def is_entry(nid: str, rel: str) -> bool:
        if nid in entries or (owner.get(nid) in entries):
            return True
        if _ENTRY_PATH.search(rel):
            return True
        stem = re.sub(r"\.[a-z]+$", "", rel)
        if any(stem == m or stem.endswith("/" + m) or stem == "src/" + m for m in scripts):
            return True
        if rel in pkg_entries or any(rel == e or rel.endswith("/" + e) for e in pkg_entries):
            return True
        return False
    nb_age: dict[str, int | None] = dict(age_of)
    nb_db = _cache_db()

    def age(i):
        if i in nb_age:
            return nb_age[i]
        n = all_nodes.get(i)
        v = None
        if n and n.get("file") and n.get("line"):
            rel = n["file"][len(prefix):] if prefix else n["file"]
            if rel in blobs:
                if rel not in blamed:
                    blamed[rel] = blame_file(root, rel, blobs[rel], head_sha, ignore, nb_db)
                a0 = max(1, int(n["line"]))
                seg = blamed[rel][a0 - 1:max(a0, int(n["end_line"] or a0))]
                if seg:
                    v = int((now - max(seg)[0]) // 86400)
        nb_age[i] = v
        return v

    results = []
    for r in out:
        if r["age_days"] < days:
            continue
        nid = r["id"]
        callers_ = set(callers.get(nid, ()))
        callees_ = set(callees.get(nid, ()))
        if r["kind"] in ("class", "interface", "trait", "enum"):
            for m in members.get(nid, ()):
                callers_ |= callers.get(m, set())
        entry = is_entry(nid, r["rel"])
        reached = bool(callers_) or entry or r["kind"] == "route"
        label, why = "old", []
        moved = []
        for side, ids in (("caller", callers_), ("callee", callees_)):
            for o in ids:
                a = age(o)
                if a is not None and a < recent_days:
                    moved.append(f"{side} {Q.short_id(o)} changed {a}d ago")
        try:
            sib = Q.siblings(st, nid, limit=40)
            sib_ids = [h["sibling"] for h in sib.get("hierarchy") or []]
            sib_ids += [m["id"] for m in sib.get("same_method_in_siblings") or []]
            sib_ids += [m["node"] for m in (sib.get("shared_resources") or [])[:10]]
            for sid in dict.fromkeys(sib_ids):
                a = age(sid) if sid and sid != nid else None
                if a is not None and a < recent_days:
                    moved.append(f"sibling {Q.short_id(sid)} changed {a}d ago")
        except Exception:  # noqa: BLE001
            pass
        if not reached and not moved:
            label = "likely unused"
            why.append("no caller, route, frontend API call, job, listener or binding reaches it")
        else:
            if moved:
                label = "likely left behind"
                why = moved[:3]
            elif entry and not moved:
                label = "entry point (old)"
                why = ["reachable from outside the repo (route, command, job, listener, page, package or CLI entry)"]
            else:
                has_test = nid in tested or any(m in tested for m in members.get(nid, ()))
                if has_test:
                    label = "likely stable"
                    why = ["reached by tests; callers and callees are quiet too"]
                else:
                    why = ["no test reaches it"]
        results.append({"id": nid, "name": n_name(r), "kind": r["kind"], "file": r["rel"], "line": r["line"],
                        "module": _module_of(r, prefix), "last_change": time.strftime("%Y-%m-%d", time.gmtime(r["time"])),
                        "age_days": r["age_days"], "commit": r["commit"], "label": label, "why": why})
    nb_db.commit()
    nb_db.close()
    order = {lb: i for i, lb in enumerate(LABELS)}
    results.sort(key=lambda x: (order[x["label"]], -x["age_days"], x["file"], x["line"] or 0))
    total = len(results)
    shown = results if not limit else results[:limit]
    groups: dict[str, list] = defaultdict(list)
    for x in shown:
        groups[x["module"]].append(x)
    counts = {lb: sum(1 for x in results if x["label"] == lb) for lb in LABELS}
    return {"older_than": older_than, "older_than_days": days, "recent_days": recent_days, "head": head_sha[:8],
            "ignored_revs": len(ignore), "total": total, "shown": len(shown), "counts": counts,
            "modules": [{"module": m, "symbols": v} for m, v in sorted(groups.items())], "caveat": CAVEAT}


def n_name(r: dict) -> str:
    from . import query as Q
    return Q.short_id(r["id"]) if r["kind"] != "route" else (r.get("name") or Q.short_id(r["id"]))


def render(res: dict, md: bool = False) -> str:
    out = []
    c = res["counts"]
    head = (f"stale: {res['total']} symbols unchanged for {res['older_than']} or more (head {res['head']}): "
            + ", ".join(f"{c[lb]} {lb}" for lb in LABELS))
    out.append(f"## {head}" if md else head)
    if res["shown"] < res["total"]:
        out.append(f"showing {res['shown']} (--limit 0 for all)")
    for g in res["modules"]:
        out.append("")
        out.append(f"### {g['module']}" if md else f"{g['module']}")
        for s in g["symbols"]:
            loc = f"{s['file']}:{s['line']}" if s.get("line") else s["file"]
            line = (f"{loc}  {s['name']}  ({s['kind']})  last change {s['last_change']} ({s['age_days']}d)  "
                    f"{s['label']}" + (f": {'; '.join(s['why'])}" if s["why"] else ""))
            out.append(f"- {line}" if md else f"  {line}")
    out.append("")
    out.append(res["caveat"])
    return "\n".join(out)


def to_json(res: dict) -> str:
    return json.dumps(res, indent=1)
