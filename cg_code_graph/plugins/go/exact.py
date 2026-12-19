"""Go exact layer: scip-go symbols mapped onto the Go plugin's node ids.

Where the index comes from, in order:
  1. a `--scip` file whose documents include `.go`;
  2. `$CG_GO_SCIP_FILE`;
  3. a scip-go run when exact mode is on (default) and both `go` and `scip-go` are installed.
     The run is cached with the runner cache. `CG_GO_SCIP=0` or `.cg.yaml` `go: {scip: off}`
     turns it off.

Definitions match tree-sitter declarations by (file, line, name). Exact CALLS replace the
heuristic call edges of files the index covers.
"""
from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

from ... import presets
from ...core.env import get as cg_env
from ...core.model import EXACT, HEURISTIC
from ..native import runner, scipread
from .setup_scip import find_go, find_scip_go

CALL_KINDS = ("CALLS",)


def exact_enabled(project=None) -> bool:
    if cg_env("GO_SCIP", "1") == "0":
        return False
    cfg = ((getattr(project, "options", None) or {}).get("config") or {}).get("go") or {}
    val = cfg.get("scip")
    if val in (False, "off", "0", "none", "false"):
        return False
    return True


def _has_go_docs(path: str) -> bool:
    try:
        idx = scipread.load(path)
    except Exception:
        return False
    return any(p.endswith(".go") for p in idx.docs)


def _consume(project, path: str) -> None:
    consumed = project.options.setdefault("scip_consumed", [])
    if path not in consumed:
        consumed.append(path)
    by = project.options.setdefault("scip_consumed_by", {})
    langs = by.setdefault(path, [])
    if "go" not in langs:
        langs.append("go")


def fingerprint_files(root: Path) -> list[str]:
    out = []
    skip = set(presets.skip_dirs("common", "scan_skip_dirs")) | {"out"}
    if not root.is_dir():
        return out
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in skip and not d.startswith("."))
        rel = os.path.relpath(dp, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        for f in sorted(fns):
            if f.endswith(".go") or f in ("go.mod", "go.sum", "go.work", "go.work.sum"):
                out.append(f"{rel}/{f}" if rel else f)
    return out


def find_index(project, files: list[str]) -> tuple[Path | None, dict]:
    """(SCIP path or None, info). info['status'] explains a missing index."""
    for s in project.options.get("scip") or []:
        if _has_go_docs(s):
            _consume(project, s)
            return Path(s), {"source": "--scip", "path": str(s)}
    pre = cg_env("GO_SCIP_FILE")
    if pre:
        if Path(pre).exists():
            return Path(pre), {"source": "CG_GO_SCIP_FILE", "path": pre}
        return None, {"status": f"CG_GO_SCIP_FILE={pre} does not exist"}
    if not exact_enabled(project):
        why = "CG_GO_SCIP=0" if cg_env("GO_SCIP", "1") == "0" else "go.scip off in .cg.yaml"
        return None, {"status": f"exact mode off ({why})"}
    go = find_go()
    tool = find_scip_go()
    if not go:
        return None, {"status": "go not installed; heuristic mode (install a Go toolchain)"}
    if not tool:
        return None, {"status": "scip-go not installed; heuristic mode (cg setup go or install.sh --with go)"}
    root = Path(project.root)
    if not (root / "go.mod").is_file() and not (root / "go.work").is_file():
        # nested module: still try; scip-go needs a module
        if not any((root / f).name == "go.mod" for f in files):
            mods = list(root.rglob("go.mod"))
            if not mods:
                return None, {"status": "no go.mod / go.work: scip-go needs a module; heuristic mode"}
    ver = runner.tool_version(tool)
    hashed = fingerprint_files(root) or list(files)
    key = runner.fingerprint(root, hashed, f"{ver}|scip-go-index")
    timeout = int(cg_env("INDEXER_TIMEOUT", "3600"))
    cmd = _scip_cmd(tool)
    path, info = runner.run_cached("go", key, cmd, root, "--output", timeout)
    info.update({"indexer": ver, "source": "scip-go"})
    if path is None:
        err = info.get("error") or "scip-go run failed"
        tail = next((x.strip() for x in reversed(info.get("stderr_tail") or []) if x.strip()), "")
        info["status"] = f"scip-go run failed ({err}" + (f": {tail[:160]}" if tail else "") + "); heuristic mode"
        return None, info
    return path, info


def _scip_cmd(tool: str) -> list[str]:
    """scip-go 0.2.x uses `scip-go index`; older releases wrote index.scip from the project root."""
    try:
        import subprocess
        r = subprocess.run([tool, "index", "--help"], capture_output=True, text=True, timeout=15)
        if r.returncode == 0:
            return [tool, "index"]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return [tool]


def go_ids(symbol: str) -> tuple[str, str] | None:
    """`(node id, kind)` for a scip-go symbol, in the Go plugin's id scheme."""
    dd = scipread.descriptors(symbol)
    if not dd or not dd[1]:
        return None
    names = list(dd[1])
    while names and names[-1][1] == ")":
        names = names[:-1]
    if not names:
        return None
    last, suf = names[-1]
    pkgs = [n for n, s in names if s == "/"]
    types = [n for n, s in names if s == "#"]
    pkg = pkgs[-1] if pkgs else ""
    if suf == "/":
        return (f"package:{pkg}", "package") if pkg else None
    if suf == "#":
        fq = f"{pkg}.{last}" if pkg else last
        return (f"class:{fq}", "class") if fq else None
    if suf == "(":
        if types:
            return f"method:{pkg}.{types[-1]}.{last}", "method"
        return f"function:{pkg}.{last}", "function"
    if suf == ".":
        if types:
            # interface methods are terms in scip-go (`Greeter#Hello.`)
            return f"method:{pkg}.{types[-1]}.{last}", "method"
        return f"constant:{pkg}.{last}", "constant"
    return None


class ExactLayer:
    def __init__(self, plugin):
        self.p = plugin
        self.b = plugin.b

    def apply(self, path: Path, st: dict) -> bool:
        idx = scipread.load(path)
        gdocs = {p: d for p, d in idx.docs.items() if p.endswith(".go")}
        st["scip_documents"] = len(gdocs)
        if not gdocs:
            return False
        decl_pos = {}
        by_file = defaultdict(list)
        for d in self.p.decls.values():
            decl_pos[(d.file, d.line, d.name)] = d.id
            by_file[d.file].append(d)
        for n in self.b.nodes.values():
            if n.lang == "go" and n.file and n.line and n.name:
                decl_pos.setdefault((n.file, n.line, n.name), n.id)
        # also match by name anywhere in the declaration span
        sym = {}
        matched = unmatched = 0
        for s, defs in idx.defs.items():
            mapped = go_ids(s)
            if not mapped:
                continue
            for rel, o in defs:
                if rel not in gdocs:
                    continue
                nid = self._match(rel, o, mapped, decl_pos, by_file)
                if nid is None:
                    unmatched += 1
                    if len(st.setdefault("scip_defs_unmatched_samples", [])) < 10:
                        st["scip_defs_unmatched_samples"].append(f"{rel}:{o.line + 1}:{o.col + 1} {mapped[0]}")
                    continue
                # interface method terms map to method: nodes
                if mapped[1] == "method" and nid.startswith("field:"):
                    alt = "method:" + nid.split(":", 1)[1]
                    if alt in self.b.nodes:
                        nid = alt
                if mapped[1] == "constant" and nid not in self.b.nodes:
                    alt = "variable:" + nid.split(":", 1)[1]
                    if alt in self.b.nodes:
                        nid = alt
                if mapped[0] not in self.b.nodes and nid in self.b.nodes:
                    pass
                elif mapped[0] in self.b.nodes:
                    nid = mapped[0] if mapped[0] in self.b.nodes else nid
                # prefer the mapped id when it exists
                if mapped[0] in self.b.nodes:
                    nid = mapped[0]
                elif mapped[1] == "method":
                    # interface method declared as method:
                    pass
                elif mapped[1] == "constant":
                    var_id = "variable:" + mapped[0].split(":", 1)[1]
                    if var_id in self.b.nodes:
                        nid = var_id
                sym[s] = nid
                matched += 1
        st["scip_defs_matched"] = matched
        st["scip_defs_unmatched"] = unmatched
        w = scipread.health_warning(Path(path).name, idx.occurrences, idx.positioned,
                                    None if not matched + unmatched else matched + unmatched, matched,
                                    "the Go declarations")
        if w:
            st["scip_warning"] = w
        covered = set(gdocs)
        heur = self._remove_heuristic(covered)
        exact = set()
        owners = self._owner_index(covered)
        for rel, doc in gdocs.items():
            for o in doc.occs:
                if o.roles & scipread.DEFINITION:
                    continue
                mapped = go_ids(o.symbol)
                if not mapped:
                    continue
                nid, kind = mapped
                dst = sym.get(o.symbol)
                if dst is None:
                    if nid in self.b.nodes:
                        dst = nid
                    elif kind == "constant":
                        vid = "variable:" + nid.split(":", 1)[1]
                        dst = vid if vid in self.b.nodes else None
                    elif kind == "method":
                        dst = nid if nid in self.b.nodes else None
                if dst is None:
                    st["scip_refs_external"] = st.get("scip_refs_external", 0) + 1
                    continue
                src = self._owner(owners, rel, o.line + 1)
                if src is None or src == dst:
                    continue
                if kind in ("function", "method"):
                    self.b.add_edge(src, dst, "CALLS", rel, o.line + 1, EXACT, source="scip")
                    exact.add((src, dst, "CALLS"))
                    st["scip_references"] = st.get("scip_references", 0) + 1
                elif kind in ("class",):
                    self.b.add_edge(src, dst, "USES_TYPE", rel, o.line + 1, EXACT, source="scip")
                    st["scip_references"] = st.get("scip_references", 0) + 1
        agree = len(heur & exact)
        st["exact_vs_heuristic"] = {
            "heuristic_edges": len(heur), "exact_edges": len(exact), "agree": agree,
            "precision": round(agree / len(heur), 3) if heur else None,
            "recall": round(agree / len(exact), 3) if exact else None,
        }
        rep = getattr(self.p, "file_report", None) or {}
        seen = set(rep.get("seen") or covered)
        st["scip_files"] = len({f for f in covered & seen if f.endswith(".go")})
        return True

    def _match(self, rel, o, mapped, decl_pos, by_file):
        nid, kind = mapped
        name = nid.split(":", 1)[1].rsplit(".", 1)[-1]
        hit = decl_pos.get((rel, o.line + 1, name))
        if hit is not None:
            return hit
        for d in by_file.get(rel, ()):
            if d.name == name and d.line <= o.line + 1 <= (d.end or d.line):
                return d.id
        if nid in self.b.nodes:
            return nid
        if kind == "constant":
            vid = "variable:" + nid.split(":", 1)[1]
            if vid in self.b.nodes:
                return vid
        if kind == "method":
            # interface method stored as method:
            if nid in self.b.nodes:
                return nid
        return None

    def _remove_heuristic(self, covered: set) -> set:
        out = set()
        for key, e in list(self.b.edges.items()):
            if e.confidence != HEURISTIC or e.file not in covered:
                continue
            if e.kind in CALL_KINDS:
                n = self.b.nodes.get(e.src)
                if n is not None and n.lang == "go":
                    out.add((e.src, e.dst, e.kind))
                    del self.b.edges[key]
        return out

    def _owner_index(self, covered: set) -> dict:
        idx = defaultdict(list)
        for d in self.p.decls.values():
            if d.file in covered and d.line and d.id in self.b.nodes:
                idx[d.file].append((d.line, d.end or d.line, 0 if d.kind != "class" else 1, d.id))
        return idx

    def _owner(self, owners: dict, rel: str, line: int) -> str | None:
        best = None
        for sl, el, cls, nid in owners.get(rel, ()):
            if sl <= line <= el and nid in self.b.nodes:
                k = (cls, el - sl)
                if best is None or k < best[0]:
                    best = (k, nid)
        if best:
            return best[1]
        fid = f"file:go:{rel}"
        return fid if fid in self.b.nodes else None
