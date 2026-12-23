"""Affected-test mapping: changed files / symbols → covering tests and runner-ready targets.

`cg tests-for` (and MCP `tests_for`) starts from a git diff, `--since <sha>`, or explicit
`--symbol` / `--file` inputs, maps touched lines to graph symbols, then walks reverse
call / import / type / route / UI edges to the tests that cover them. Each hit records
why it matched and the shortest hop distance. Production symbols with no covering test
are listed as `uncovered_symbols`. Runner commands are filled in when the project files
name a known test runner.
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from pathlib import Path

from . import query as Q
from .affected import _git, _hunks, _parse_name_status, file_changes, git_changes
from .core.model import TEST_EDGE_KINDS

# Reverse walk: application call-like edges plus the test edges `tests_covering` uses,
# and the non-propagating import / type / instantiate edges the issue asks to follow.
WALK_KINDS = list(dict.fromkeys(
    list(Q.CALL_LIKE) + list(TEST_EDGE_KINDS) + [
        "IMPORTS", "USES_TYPE", "REFERENCES_TYPE", "INSTANTIATES", "REFERENCES",
        "INJECTS", "RENDERS", "NAVIGATES_TO", "USES_COMPOSABLE", "USES_STORE",
    ]
))

def _is_test_row(node: dict) -> bool:
    """A test case: a `test` node or a function marked `entry_kind=test`. Helpers in test files stay out."""
    return node.get("kind") == "test" or node.get("entry_kind") == "test"


def _attrs(node: dict) -> dict:
    raw = node.get("attrs")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}") or {}
    except ValueError:
        return {}


def _rows(st, ids: list[str]) -> dict[str, dict]:
    info = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = ",".join("?" * len(chunk))
        for r in st.q(f"SELECT id, kind, name, fqn, file, line, end_line, module, entry_kind, attrs, lang "
                      f"FROM nodes WHERE id IN ({q})", chunk):
            info[r["id"]] = dict(r)
    return info


# --------------------------------------------------------------------------- git inputs

def _range_changes(root, spec: str) -> list[dict]:
    """`git diff A..B` / `A...B`: committed range only (no working tree, no untracked)."""
    listed = _parse_name_status(_git(root, ["diff", "--relative", "--no-color", "-M", "-z",
                                            "--name-status", spec, "--"]))
    ranges = _hunks(_git(root, ["diff", "--relative", "--no-color", "--no-ext-diff", "--no-textconv",
                                "--src-prefix=a/", "--dst-prefix=b/", "-M", "-U0", spec, "--"]))
    return _fill_ranges(listed, ranges)


def _staged_changes(root) -> list[dict]:
    """Index versus HEAD (`git diff --cached`). Untracked files are left out."""
    listed = _parse_name_status(_git(root, ["diff", "--cached", "--relative", "--no-color", "-M", "-z",
                                            "--name-status", "--"]))
    ranges = _hunks(_git(root, ["diff", "--cached", "--relative", "--no-color", "--no-ext-diff",
                                "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", "-M", "-U0", "--"]))
    return _fill_ranges(listed, ranges)


def _fill_ranges(listed, ranges) -> list[dict]:
    out = []
    for ch in listed:
        status = ch["status"]
        if status in ("A", "D"):
            ch["ranges"] = None
        elif status == "R":
            ch["ranges"] = list(ranges.get(ch["path"]) or [])
        else:
            if status not in ("M",):
                ch["status"] = "M"
            ch["ranges"] = list(ranges.get(ch["path"]) or [])
        if status != "R":
            ch["old_path"] = None
        out.append(ch)
    return out


def diff_changes(root, spec: str | None) -> list[dict]:
    """`--diff` value → change list.

    None / '' / 'worktree' / 'HEAD': working tree + index + untracked versus HEAD.
    'staged' / 'cached': index versus HEAD.
    'A..B' / 'A...B': that committed range.
    anything else: treated as a git revision (working tree versus that revision).
    """
    raw = (spec or "").strip()
    if raw in ("", "worktree", "working-tree", "working_tree"):
        return git_changes(root, "HEAD")
    if raw in ("staged", "cached", "--cached", "--staged"):
        return _staged_changes(root)
    if ".." in raw:
        return _range_changes(root, raw)
    return git_changes(root, raw)


def collect_changes(root, *, diff: str | None = None, since: str | None = None,
                    files: list[str] | None = None) -> tuple[list[dict], str | None]:
    """Union of --diff / --since / --file inputs. Returns (changes, label)."""
    changes, label = [], None
    if since:
        changes.extend(git_changes(root, since))
        label = since
    if diff is not None:
        changes.extend(diff_changes(root, diff))
        label = label or (diff or "HEAD")
    if files:
        have = {c["path"] for c in changes}
        for ch in file_changes(files, root):
            if ch["path"] not in have:
                changes.append(ch)
                have.add(ch["path"])
        label = label or "files"
    # de-dupe by path, keeping the first (diff / since wins over a whole-file --file)
    seen, out = set(), []
    for ch in changes:
        if ch["path"] in seen:
            continue
        seen.add(ch["path"])
        out.append(ch)
    return out, label


def symbols_for_changes(st, changes: list[dict]) -> tuple[list[str], list[dict], list[str]]:
    """Map each change to innermost graph symbols. Returns (ids, file rows, not_indexed)."""
    from .affected import _symbols
    files, not_indexed, picked, seen = [], [], [], set()
    for change in changes:
        ids = [i for i in _symbols(st, change) if i not in seen]
        for i in ids:
            seen.add(i)
        if not ids:
            not_indexed.append(change["path"])
        files.append({"path": change["path"], "status": change.get("status") or "M",
                      "symbols": len(ids), "ranges": change.get("ranges")})
        picked.extend(ids)
    return picked, files, not_indexed


def resolve_symbols(st, specs: list[str]) -> list[str]:
    ids, seen = [], set()
    for spec in specs:
        found = Q.resolve_targets(st, spec)
        if not found:
            # a file path that resolve_targets missed still expands through file_symbols
            found = Q.file_symbols(st, spec)
        for i in found:
            if i not in seen:
                seen.add(i)
                ids.append(i)
    return ids


# --------------------------------------------------------------------------- discovery

def _orig_kind(edge_attrs) -> str:
    try:
        a = json.loads(edge_attrs or "{}") if isinstance(edge_attrs, str) else (edge_attrs or {})
    except ValueError:
        a = {}
    return a.get("orig") or ""


def _reason_from_path(path: list[dict], test_row: dict, hops: int) -> str:
    klass = Q.test_class({"file": test_row.get("file"), "framework": test_row.get("framework"),
                          "name": test_row.get("name")})
    if klass == "ui":
        return "snapshot_or_ui"
    if not path:
        return "direct_call" if hops <= 1 else "transitive_caller"
    first = path[0]
    kind = first.get("kind") or ""
    orig = first.get("orig") or ""
    if kind in ("TEST_CALLS", "TEST_HTTP", "TEST_VISITS") or orig in ("CALLS", "HTTP_CALLS"):
        return "direct_call" if hops <= 1 or kind.startswith("TEST_") else "transitive_caller"
    if kind == "IMPORTS" or orig == "IMPORTS" or (kind == "TEST_USES" and orig == "IMPORTS"):
        return "direct_import"
    if kind.startswith("TEST_") and hops <= 1:
        if orig in ("IMPORTS",):
            return "direct_import"
        return "direct_call"
    if hops <= 1:
        return "direct_call"
    return "transitive_caller"


def _walk_tests(st, seeds: list[str], depth: int | None, min_conf: str) -> list[dict]:
    """Reverse walk over call / import / type / route / UI / test edges; return reached test cases."""
    if not seeds:
        return []
    max_depth = 30 if not depth else max(depth, 1)
    reached = Q.reverse_closure(st, seeds, kinds=WALK_KINDS, min_conf=min_conf,
                                max_depth=max_depth, seed_inst=True)
    ids = list(reached)
    info = _rows(st, ids)
    hits = []
    for nid, hops in reached.items():
        node = info.get(nid)
        if not node or not _is_test_row(node) or hops <= 0:
            continue
        a = _attrs(node)
        hits.append({"test": nid, "name": node.get("name"), "file": node.get("file"),
                     "line": node.get("line"), "framework": a.get("framework"), "fqn": node.get("fqn"),
                     "reason": "direct_call" if hops <= 1 else "transitive_caller",
                     "hops": hops,
                     "class": Q.test_class({"file": node.get("file"), "framework": a.get("framework"),
                                            "name": node.get("name")})})
    return hits


def _covering_for_seeds(st, seeds: list[str], depth: int | None, min_conf: str) -> dict:
    """Union covering tests for `seeds`, plus per-seed coverage for uncovered reporting."""
    near = None if not depth else depth
    union = Q.tests_covering(st, "", targets=seeds, min_conf=min_conf, near_depth=near) if seeds else {
        "direct": [], "transitive": [], "ui": [], "stats": {}}
    extra = _walk_tests(st, seeds, depth, min_conf)
    union.setdefault("direct", [])
    # stash extra walk hits on the union so tests_for can merge them
    union["_walk"] = extra
    per_seed = {}
    for sid in seeds:
        one = Q.tests_covering(st, "", targets=[sid], min_conf=min_conf, near_depth=near)
        hits = (one.get("direct") or []) + (one.get("transitive") or []) + (one.get("ui") or [])
        hits += _walk_tests(st, [sid], depth, min_conf)
        per_seed[sid] = hits
    return union, per_seed


def _import_tests(st, seed_ids: list[str], seed_files: set[str], min_conf: str) -> list[dict]:
    """Tests whose file IMPORTs a changed module, or whose TEST_USES orig is IMPORTS."""
    if not seed_ids and not seed_files:
        return []
    files = set(seed_files)
    # module / file nodes only when the caller asked for file-level coverage
    dests = set(seed_ids)
    for path in files:
        dests |= {r["id"] for r in st.q(
            "SELECT id FROM nodes WHERE file=? AND kind IN ('module', 'file')", (path,))}
        dests |= {r["id"] for r in st.q(
            "SELECT id FROM nodes WHERE file LIKE ? ESCAPE '\\' AND kind IN ('module', 'file')",
            ("%/" + path.replace("_", "\\_").replace("%", "\\%"),))}
    if not dests:
        return []
    hits = []
    dest_list = list(dests)
    for i in range(0, len(dest_list), 400):
        chunk = dest_list[i:i + 400]
        q = ",".join("?" * len(chunk))
        rows = st.q(
            f"SELECT e.src, e.dst, e.kind, e.file, e.line, e.attrs, n.kind AS skind, n.name, n.file AS sfile, "
            f"n.line AS sline, n.entry_kind, n.attrs AS sattrs, n.fqn "
            f"FROM edges e JOIN nodes n ON n.id = e.src "
            f"WHERE e.dst IN ({q}) AND e.kind IN ('IMPORTS', 'TEST_USES', 'TEST_CALLS')",
            chunk)
        for r in rows:
            src_node = {"kind": r["skind"], "entry_kind": r["entry_kind"], "attrs": r["sattrs"]}
            if r["kind"] != "IMPORTS" and not _is_test_row(src_node):
                continue
            orig = _orig_kind(r["attrs"])
            if r["kind"] == "TEST_USES" and orig not in ("IMPORTS", "REFERENCES", "REFERENCES_TYPE",
                                                         "USES_TYPE", "INSTANTIATES", ""):
                # still accept TEST_USES of the module itself
                if orig not in ("IMPORTS",):
                    pass
            if r["kind"] == "IMPORTS":
                # importer may be a test module: collect test cases in that file
                test_file = r["sfile"] or r["file"]
                if not test_file:
                    continue
                cases = st.q("SELECT id, name, file, line, attrs, kind, entry_kind, fqn FROM nodes "
                             "WHERE file=? AND (kind='test' OR entry_kind='test')", (test_file,))
                if not cases:
                    # maybe the importer is not test code
                    continue
                for c in cases:
                    a = _attrs(dict(c))
                    hits.append({"test": c["id"], "name": c["name"], "file": c["file"], "line": c["line"],
                                 "framework": a.get("framework"), "fqn": c["fqn"],
                                 "reason": "direct_import", "hops": 1, "class": Q.test_class(
                                     {"file": c["file"], "framework": a.get("framework"), "name": c["name"]})})
                continue
            if not _is_test_row(src_node):
                continue
            a = _attrs({"attrs": r["sattrs"]})
            reason = "direct_import" if (r["kind"] == "TEST_USES" and orig in ("IMPORTS", "REFERENCES",
                                                                              "REFERENCES_TYPE", "USES_TYPE")) \
                else "direct_call"
            hits.append({"test": r["src"], "name": r["name"], "file": r["sfile"], "line": r["sline"],
                         "framework": a.get("framework"), "fqn": r["fqn"],
                         "reason": reason, "hops": 1,
                         "class": Q.test_class({"file": r["sfile"], "framework": a.get("framework"),
                                                "name": r["name"]})})
    return hits


def _stem_keys(path: str) -> set[str]:
    p = Path(path)
    stem = p.stem
    keys = {stem.lower()}
    for prefix in ("test_", "test"):
        if stem.lower().startswith(prefix) and len(stem) > len(prefix):
            keys.add(stem[len(prefix):].lower().lstrip("_"))
    for suffix in ("_test", ".test", ".spec", "Test", "Tests", "_spec", "Spec"):
        if stem.endswith(suffix) and len(stem) > len(suffix):
            keys.add(stem[: -len(suffix)].lower().rstrip("._"))
    return {k for k in keys if k}


def _same_module_tests(st, prod_files: set[str]) -> list[dict]:
    """Tests in the same module / matching test-file name as a changed production file."""
    if not prod_files:
        return []
    tests = [dict(r) for r in st.q(
        "SELECT id, name, file, line, attrs, kind, entry_kind, fqn, module FROM nodes "
        "WHERE (kind='test' OR entry_kind='test') AND file IS NOT NULL")]
    prod_dirs = {str(Path(f).parent).replace("\\", "/") for f in prod_files}
    prod_stems = set()
    for f in prod_files:
        prod_stems |= _stem_keys(f)
        prod_stems.add(Path(f).stem.lower())
    hits = []
    for t in tests:
        tf = t.get("file") or ""
        tdir = str(Path(tf).parent).replace("\\", "/")
        tkeys = _stem_keys(tf)
        same_dir = tdir in prod_dirs and tdir not in (".", "")
        name_match = bool(tkeys & prod_stems)
        # tests/test_util.py ↔ app/util.py
        if not name_match:
            for f in prod_files:
                stem = Path(f).stem.lower()
                tstem = Path(tf).stem.lower()
                if tstem in (f"test_{stem}", f"{stem}_test", f"{stem}.test", f"{stem}.spec",
                             f"{stem}test", f"{stem}tests"):
                    name_match = True
                    break
        if not (same_dir or name_match):
            continue
        a = _attrs(t)
        hits.append({"test": t["id"], "name": t["name"], "file": tf, "line": t["line"],
                     "framework": a.get("framework"), "fqn": t.get("fqn"),
                     "reason": "same_module_test", "hops": 1,
                     "class": Q.test_class({"file": tf, "framework": a.get("framework"), "name": t["name"]})})
    return hits


def _test_entry(raw: dict, reason: str | None = None, hops: int | None = None) -> dict:
    a_fw = raw.get("framework")
    klass = raw.get("class") or Q.test_class(raw)
    why = reason or raw.get("reason")
    hop = hops if hops is not None else raw.get("hops", raw.get("depth", 1))
    if klass == "ui":
        why = "snapshot_or_ui"
    return {"test": raw.get("test") or raw.get("id"), "name": raw.get("name"),
            "file": raw.get("file"), "line": raw.get("line"), "framework": a_fw,
            "fqn": raw.get("fqn"), "reason": why, "hops": hop, "class": klass,
            "via": raw.get("via")}


def tests_for(st, *, changes: list[dict] | None = None, symbols: list[str] | None = None,
              files: list[str] | None = None, root: str | None = None, depth: int = 3,
              min_conf: str = "heuristic", max_targets: int = 200) -> dict:
    """Map changes / symbols / files to covering tests, runner commands, and uncovered symbols."""
    root = root or (st.meta() or {}).get("root") or os.getcwd()
    changes = list(changes or [])
    if files:
        have = {c["path"] for c in changes}
        for ch in file_changes(files, root):
            if ch["path"] not in have:
                changes.append(ch)
    picked, file_rows, not_indexed = symbols_for_changes(st, changes) if changes else ([], [], [])
    extra = resolve_symbols(st, symbols or [])
    for i in extra:
        if i not in picked:
            picked.append(i)
    info = _rows(st, picked)
    changed_tests, seeds = [], []
    for nid in picked:
        node = info.get(nid)
        if node is None:
            continue
        if _is_test_row(node):
            a = _attrs(node)
            changed_tests.append(_test_entry({
                "test": nid, "name": node.get("name"), "file": node.get("file"),
                "line": node.get("line"), "framework": a.get("framework"), "fqn": node.get("fqn"),
            }, reason="changed_test", hops=0))
        else:
            seeds.append(node)
    seeds.sort(key=lambda n: (n.get("file") or "", n.get("line") or 0, n["id"]))
    cap = max_targets if max_targets and max_targets > 0 else None
    walked = seeds[:cap] if cap is not None else seeds
    truncated = {"symbols": len(seeds), "walked": len(walked)} if cap is not None and len(seeds) > cap else None
    seed_ids = [n["id"] for n in walked]
    union, per_seed = _covering_for_seeds(st, seed_ids, depth, min_conf)

    by_id: dict[str, dict] = {}

    def _keep(entry: dict):
        tid = entry.get("test")
        if not tid:
            return
        # one row per test case: prefer the test: node, then the shorter hop
        key = f"{entry.get('file') or ''}::{entry.get('name') or tid}"
        prev = by_id.get(key)
        if prev is None:
            by_id[key] = entry
            return
        prev_h, new_h = prev.get("hops") if prev.get("hops") is not None else 99, \
            entry.get("hops") if entry.get("hops") is not None else 99
        prev_case = str(prev.get("test") or "").startswith("test:")
        new_case = str(tid).startswith("test:")
        # a graph reason always beats same_module_test, even when the module hop is shorter
        if prev.get("reason") != "same_module_test" and entry.get("reason") == "same_module_test":
            return
        better_reason = prev.get("reason") == "same_module_test" and entry.get("reason") != "same_module_test"
        if better_reason or new_h < prev_h or (new_h == prev_h and new_case and not prev_case):
            by_id[key] = entry

    for key in ("direct", "transitive", "ui"):
        for t in union.get(key) or []:
            hops = t.get("depth") or t.get("app_depth") or 1
            path = t.get("path") or []
            # enrich path hops with orig when present on the edge attrs — tests_covering path
            # rows carry `kind`; orig is looked up only when needed
            reason = "snapshot_or_ui" if key == "ui" or t.get("class") == "ui" else (
                "direct_call" if key == "direct" else "transitive_caller")
            if key == "direct":
                reason = _reason_from_path(path, t, hops)
                if reason == "transitive_caller":
                    reason = "direct_call"
            elif t.get("class") == "ui":
                reason = "snapshot_or_ui"
            _keep(_test_entry({**t, "class": t.get("class") or Q.test_class(t)}, reason=reason, hops=hops))
    for t in union.get("_walk") or []:
        _keep(_test_entry(t))

    prod_files = {n.get("file") for n in walked if n.get("file")}
    prod_files |= {c["path"] for c in changes if c.get("status") != "D"}
    # Module-level imports cover a changed file. A lone --symbol stays on the reverse walk
    # so importing the module does not pull every test of every sibling function.
    # Module-level imports cover a changed file. A lone --symbol stays on edges into that symbol.
    import_files = prod_files if changes else set()
    for hit in _import_tests(st, seed_ids, import_files, min_conf):
        _keep(_test_entry(hit))
    for hit in _same_module_tests(st, {f for f in prod_files if f}):
        # only add same-module when this test is not already a closer graph hit
        if hit["test"] not in by_id:
            _keep(_test_entry(hit))

    for t in changed_tests:
        _keep(t)

    tests = sorted(by_id.values(), key=lambda t: (t.get("file") or "", t.get("line") or 0, t.get("name") or ""))
    test_files = sorted({t["file"] for t in tests if t.get("file")})

    # A symbol is covered when a test reaches it (call, HTTP, type use, transitive caller).
    # same_module_test / a module-level import still add tests to run, but do not hide an
    # unreached production symbol.
    covered_ids = {sid for sid, hits in per_seed.items() if hits}
    uncovered = []
    for n in walked:
        if n["id"] in covered_ids:
            continue
        uncovered.append({"id": n["id"], "name": n.get("name"), "fqn": n.get("fqn"),
                          "file": n.get("file"), "line": n.get("line"), "kind": n.get("kind")})

    runners = runner_commands(root, tests)
    stats = {
        "tests": len(tests), "files": len(test_files), "symbols": len(seeds),
        "changed_tests": len(changed_tests), "uncovered": len(uncovered),
        "direct": sum(1 for t in tests if t.get("reason") in ("direct_call", "direct_import")),
        "transitive": sum(1 for t in tests if t.get("reason") == "transitive_caller"),
        "ui": sum(1 for t in tests if t.get("reason") == "snapshot_or_ui"),
    }
    return {
        "root": str(root), "depth": depth, "files": file_rows, "not_indexed": not_indexed,
        "symbols": [{"id": n["id"], "name": n.get("name"), "fqn": n.get("fqn"),
                     "file": n.get("file"), "line": n.get("line"), "kind": n.get("kind")}
                    for n in walked],
        "tests": tests, "test_files": test_files, "runners": runners,
        "uncovered_symbols": uncovered, "changed_tests": changed_tests,
        "truncated": truncated, "stats": stats,
        "commands": [r["command"] for r in runners],
    }


# --------------------------------------------------------------------------- runners

def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _exists(root: Path, *names: str) -> bool:
    return any((root / n).exists() for n in names)


def detect_js_runner(root: Path) -> str | None:
    pkg = _read_json(root / "package.json")
    deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {}),
            **(pkg.get("peerDependencies") or {})}
    scripts = " ".join(str(v) for v in (pkg.get("scripts") or {}).values())
    blob = " ".join(list(deps) + [scripts]).lower()
    if "vitest" in blob or _exists(root, "vitest.config.ts", "vitest.config.js", "vitest.config.mts",
                                   "vitest.config.mjs"):
        return "vitest"
    if "jest" in blob or _exists(root, "jest.config.js", "jest.config.ts", "jest.config.mjs",
                                 "jest.config.cjs", "jest.config.json"):
        return "jest"
    return None


def detect_php_runner(root: Path) -> str:
    if (root / "artisan").is_file():
        return "artisan"
    return "phpunit"


def detect_swift_runner(root: Path) -> str:
    if any(root.glob("*.xcodeproj")) or any(root.glob("*.xcworkspace")):
        return "xcodebuild"
    if (root / "Package.swift").is_file():
        return "swift"
    return "swift"


def detect_dart_runner(root: Path) -> str:
    pub = root / "pubspec.yaml"
    if pub.is_file():
        try:
            text = pub.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if re.search(r"(?m)^\s*flutter\s*:", text) or "sdk: flutter" in text:
            return "flutter"
    return "dart"


def _quote(paths: list[str]) -> str:
    out = []
    for p in paths:
        if re.search(r"[^\w./:@+-]", p):
            out.append("'" + p.replace("'", "'\\''") + "'")
        else:
            out.append(p)
    return " ".join(out)


def _ext(path: str) -> str:
    return Path(path).suffix.lower()


def _jvm_fqcn(t: dict) -> str | None:
    fqn = t.get("fqn") or ""
    # method:pkg.Class.method or pkg.Class
    if fqn:
        parts = re.split(r"[.#]", fqn)
        # drop trailing method if the last segment looks like a test method
        if len(parts) >= 2 and (parts[-1].startswith("test") or parts[-1][:1].islower()):
            cls = ".".join(parts[:-1])
            if cls:
                return cls
        if "." in fqn:
            return fqn.rsplit(".", 1)[0] if fqn.rsplit(".", 1)[-1][:1].islower() else fqn
    file = t.get("file") or ""
    stem = Path(file).stem
    # src/test/java/com/foo/BarTest.java → com.foo.BarTest
    m = re.search(r"(?:src/(?:test|androidTest)/(?:java|kotlin)/)(.+)\.(?:java|kt)$", file.replace("\\", "/"))
    if m:
        return m.group(1).replace("/", ".")
    return stem or None


def _swift_target_class(t: dict) -> tuple[str, str]:
    file = (t.get("file") or "").replace("\\", "/")
    cls = Path(file).stem
    parts = file.split("/")
    target = next((p for p in parts if p.endswith("Tests") or p.endswith("UITests")), None)
    if not target:
        target = parts[-2] if len(parts) >= 2 else "Tests"
    return target, cls


def _go_package(path: str) -> str:
    d = str(Path(path).parent).replace("\\", "/")
    if d in (".", ""):
        return "."
    return "./" + d.lstrip("./")


def runner_commands(root, tests: list[dict]) -> list[dict]:
    """One runner-ready command per detected ecosystem, stable order."""
    root_p = Path(root)
    by_eco: dict[str, list[dict]] = defaultdict(list)
    for t in tests:
        f = t.get("file") or ""
        ext = _ext(f)
        if ext == ".py":
            by_eco["python"].append(t)
        elif ext in (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs"):
            by_eco["javascript"].append(t)
        elif ext == ".go":
            by_eco["go"].append(t)
        elif ext == ".rs":
            by_eco["rust"].append(t)
        elif ext == ".php":
            by_eco["php"].append(t)
        elif ext in (".java", ".kt", ".kts"):
            by_eco["jvm"].append(t)
        elif ext == ".swift":
            by_eco["swift"].append(t)
        elif ext == ".dart":
            by_eco["dart"].append(t)
    out = []
    if by_eco["python"]:
        paths = sorted({t["file"] for t in by_eco["python"] if t.get("file")})
        out.append({"ecosystem": "python", "runner": "pytest",
                    "command": "pytest " + _quote(paths), "paths": paths})
    if by_eco["javascript"]:
        paths = sorted({t["file"] for t in by_eco["javascript"] if t.get("file")})
        js = detect_js_runner(root_p) or "vitest"
        if js == "jest":
            cmd = "jest " + _quote(paths)
        else:
            cmd = "vitest run " + _quote(paths)
        out.append({"ecosystem": "javascript", "runner": js, "command": cmd, "paths": paths})
    if by_eco["go"]:
        pkgs = sorted({_go_package(t["file"]) for t in by_eco["go"] if t.get("file")})
        out.append({"ecosystem": "go", "runner": "go test",
                    "command": "go test " + _quote(pkgs), "paths": pkgs})
    if by_eco["rust"]:
        files = sorted({t["file"] for t in by_eco["rust"] if t.get("file")})
        integ = [Path(f).stem for f in files if "/tests/" in f.replace("\\", "/") or f.replace("\\", "/").startswith("tests/")]
        if integ and all(("/tests/" in f.replace("\\", "/") or f.replace("\\", "/").startswith("tests/")) for f in files):
            cmd = "cargo test " + " ".join(f"--test {n}" for n in integ)
        elif integ:
            cmd = "cargo test " + " ".join(f"--test {n}" for n in integ)
        else:
            cmd = "cargo test"
        out.append({"ecosystem": "rust", "runner": "cargo test", "command": cmd, "paths": files})
    if by_eco["php"]:
        paths = sorted({t["file"] for t in by_eco["php"] if t.get("file")})
        kind = detect_php_runner(root_p)
        if kind == "artisan":
            cmd = "php artisan test " + _quote(paths)
            runner = "artisan"
        else:
            bin_ = "vendor/bin/phpunit" if (root_p / "vendor/bin/phpunit").exists() else "phpunit"
            cmd = f"{bin_} " + _quote(paths)
            runner = "phpunit"
        out.append({"ecosystem": "php", "runner": runner, "command": cmd, "paths": paths})
    if by_eco["jvm"]:
        fqcns = []
        for t in by_eco["jvm"]:
            fq = _jvm_fqcn(t)
            if fq and fq not in fqcns:
                fqcns.append(fq)
        gradle = "./gradlew" if (root_p / "gradlew").exists() else "gradle"
        parts = [f"{gradle} test"] + [f"--tests {fq}" for fq in fqcns]
        # gradle accepts repeated --tests
        cmd = f"{gradle} test " + " ".join(f"--tests {fq}" for fq in fqcns) if fqcns else f"{gradle} test"
        out.append({"ecosystem": "jvm", "runner": "gradle", "command": cmd,
                    "paths": sorted({t["file"] for t in by_eco["jvm"] if t.get("file")})})
    if by_eco["swift"]:
        kind = detect_swift_runner(root_p)
        paths = sorted({t["file"] for t in by_eco["swift"] if t.get("file")})
        if kind == "xcodebuild":
            flags = []
            for t in by_eco["swift"]:
                target, cls = _swift_target_class(t)
                flag = f"-only-testing:{target}/{cls}"
                if flag not in flags:
                    flags.append(flag)
            cmd = "xcodebuild test " + " ".join(flags)
            runner = "xcodebuild"
        else:
            classes = []
            for t in by_eco["swift"]:
                _, cls = _swift_target_class(t)
                if cls not in classes:
                    classes.append(cls)
            cmd = "swift test " + " ".join(f"--filter {c}" for c in classes)
            runner = "swift"
        out.append({"ecosystem": "swift", "runner": runner, "command": cmd, "paths": paths})
    if by_eco["dart"]:
        paths = sorted({t["file"] for t in by_eco["dart"] if t.get("file")})
        kind = detect_dart_runner(root_p)
        cmd = f"{kind} test " + _quote(paths)
        out.append({"ecosystem": "dart", "runner": kind, "command": cmd, "paths": paths})
    return out


# --------------------------------------------------------------------------- render

def render_paths(res: dict) -> str:
    return "\n".join(res.get("test_files") or [])


def render_runner(res: dict) -> str:
    cmds = [r["command"] for r in res.get("runners") or [] if r.get("command")]
    return "\n".join(cmds)


def render_text(res: dict, limit: int = 80) -> str:
    stats = res.get("stats") or {}
    files = res.get("files") or []
    symbols = res.get("symbols") or []
    tests = res.get("tests") or []
    uncovered = res.get("uncovered_symbols") or []
    lines = [f"changed: {len(files)} file(s), {len(symbols)} symbol(s); "
             f"tests: {len(tests)} in {len(res.get('test_files') or [])} file(s); "
             f"uncovered: {len(uncovered)}"]
    if files:
        lines.append("files:")
        for f in files:
            n = f.get("symbols") or 0
            extra = ""
            if f.get("ranges"):
                extra = " (lines " + ", ".join(f"{a}-{b}" for a, b in f["ranges"]) + ")"
            miss = "  not in the index" if f["path"] in (res.get("not_indexed") or []) else ""
            lines.append(f"  {f.get('status') or 'M'} {f['path']}  {n} symbol(s){extra}{miss}")
    lines.append("")
    lines.append(f"tests ({len(tests)}):")
    if not tests:
        lines.append("  (none)")
    for t in tests[:limit]:
        fw = t.get("framework") or "test"
        lines.append(f"  {t.get('file')}:{t.get('line')}  {t.get('name')} [{fw}]  "
                     f"{t.get('reason')}  hops={t.get('hops')}")
    if len(tests) > limit:
        lines.append(f"  ... {len(tests) - limit} more")
    runners = res.get("runners") or []
    lines.append("")
    lines.append(f"runners ({len(runners)}):")
    if not runners:
        lines.append("  (none)")
    for r in runners:
        lines.append(f"  {r['command']}")
    lines.append("")
    lines.append(f"uncovered symbols ({len(uncovered)}):")
    if not uncovered:
        lines.append("  (none)")
    for u in uncovered[:limit]:
        loc = f"{u.get('file')}:{u.get('line')}" if u.get("file") else "?"
        lines.append(f"  {loc}  {u.get('name')}  ({u.get('kind')})")
    if len(uncovered) > limit:
        lines.append(f"  ... {len(uncovered) - limit} more")
    cut = res.get("truncated")
    if cut:
        lines.append(f"(walked the first {cut.get('walked')} of {cut.get('symbols')} changed symbols)")
    return "\n".join(lines)


def format_result(res: dict, fmt: str) -> str:
    fmt = (fmt or "text").lower()
    if fmt == "json":
        return json.dumps(res, indent=1, default=str)
    if fmt == "paths":
        return render_paths(res)
    if fmt == "runner":
        return render_runner(res)
    return render_text(res)
