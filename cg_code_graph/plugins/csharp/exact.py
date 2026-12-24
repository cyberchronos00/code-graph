"""C# exact layer: scip-dotnet symbols mapped onto the C# plugin's node ids.

Where the index comes from, in order:
  1. a `--scip` file whose documents include `.cs`;
  2. `$CG_CSHARP_SCIP_FILE`;
  3. a scip-dotnet run when `CG_CSHARP_SCIP=1` (opt-in: restore evaluates project files and
     downloads NuGet packages). The run is cached. `.cg.yaml` `csharp: {scip: off}` turns it off.
     `csharp.project` names the `.sln` / `.slnx` / `.csproj` when the root has more than one.

Definitions match tree-sitter declarations by (file, line, name). Exact CALLS replace the
heuristic call edges of files the index covers.
"""
from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

from ... import presets
from ...core.env import flag as cg_flag, get as cg_env
from ...core.model import EXACT, HEURISTIC
from ..native import runner, scipread
from .projects import index_target
from .setup_scip import find_dotnet, find_scip_dotnet

CALL_KINDS = ("CALLS", "INSTANTIATES")


def exact_enabled(project=None) -> bool:
    cfg = ((getattr(project, "options", None) or {}).get("config") or {}).get("csharp") or {}
    val = cfg.get("scip")
    if val in (False, "off", "0", "none", "false"):
        return False
    if val in (True, "on", "1", "true"):
        return True
    return cg_flag("CSHARP_SCIP")


def _has_cs_docs(path: str) -> bool:
    try:
        idx = scipread.load(path)
    except Exception:
        return False
    return any(p.endswith(".cs") for p in idx.docs)


def _consume(project, path: str) -> None:
    consumed = project.options.setdefault("scip_consumed", [])
    if path not in consumed:
        consumed.append(path)
    by = project.options.setdefault("scip_consumed_by", {})
    langs = by.setdefault(path, [])
    if "csharp" not in langs:
        langs.append("csharp")


def fingerprint_files(root: Path) -> list[str]:
    out = []
    skip = set(presets.skip_dirs("common", "scan_skip_dirs")) | {"out", "bin", "obj"}
    if not root.is_dir():
        return out
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in skip and not d.startswith("."))
        rel = os.path.relpath(dp, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        for f in sorted(fns):
            if f.endswith((".cs", ".csproj", ".sln", ".slnx", ".props", ".targets")):
                out.append(f"{rel}/{f}" if rel else f)
    return out


def find_index(project, files: list[str]) -> tuple[Path | None, dict]:
    """(SCIP path or None, info). info['status'] explains a missing index."""
    for s in project.options.get("scip") or []:
        if _has_cs_docs(s):
            _consume(project, s)
            return Path(s), {"source": "--scip", "path": str(s)}
    pre = cg_env("CSHARP_SCIP_FILE")
    if pre:
        if Path(pre).exists():
            return Path(pre), {"source": "CG_CSHARP_SCIP_FILE", "path": pre}
        return None, {"status": f"CG_CSHARP_SCIP_FILE={pre} does not exist"}
    if not exact_enabled(project):
        return None, {"status": "exact mode off (set CG_CSHARP_SCIP=1; scip-dotnet runs dotnet restore)"}
    tool = find_scip_dotnet()
    dotnet = find_dotnet()
    if not dotnet:
        return None, {"status": "dotnet not installed; heuristic mode (install the .NET SDK)"}
    if not tool:
        return None, {"status": "scip-dotnet not installed; heuristic mode (cg setup csharp or install.sh --with csharp)"}
    root = Path(project.root)
    cfg = ((getattr(project, "options", None) or {}).get("config") or {}).get("csharp") or {}
    target = index_target(root, cfg.get("project"))
    if target is None:
        return None, {"status": "no .sln / .slnx / .csproj: scip-dotnet needs a project; heuristic mode"}
    ver = runner.tool_version(tool)
    hashed = fingerprint_files(root) or list(files)
    key = runner.fingerprint(root, hashed, f"{ver}|scip-dotnet-index|{target.name}")
    timeout = int(cg_env("INDEXER_TIMEOUT", "3600"))
    cmd = [tool, "index", str(target)]
    path, info = runner.run_cached("csharp", key, cmd, root, "--output", timeout)
    info.update({"indexer": ver, "source": "scip-dotnet", "project": str(target)})
    if path is None:
        err = info.get("error") or "scip-dotnet run failed"
        tail = next((x.strip() for x in reversed(info.get("stderr_tail") or []) if x.strip()), "")
        info["status"] = f"scip-dotnet run failed ({err}" + (f": {tail[:160]}" if tail else "") + "); heuristic mode"
        return None, info
    return path, info


def csharp_ids(symbol: str) -> tuple[str, str] | None:
    """`(node id, kind)` for a scip-dotnet symbol, in the C# plugin's id scheme."""
    dd = scipread.descriptors(symbol)
    if not dd or not dd[1]:
        return None
    names = list(dd[1])
    while names and names[-1][1] == ")":
        names = names[:-1]
    if not names:
        return None
    last, suf = names[-1]
    ns = [n for n, s in names if s == "/"]
    types = [n for n, s in names if s == "#"]
    if suf == "/":
        fq = ".".join(ns)
        return (f"namespace:{fq}", "namespace") if fq else None
    if suf == "#":
        fq = ".".join(ns + types)
        return (f"class:{fq}", "class") if fq else None
    owner = ".".join(ns + types)
    if not owner:
        return None
    if suf == "(" and last in (".ctor", "<init>", "ctor"):
        return f"constructor:{owner}.<init>", "constructor"
    if suf == "(":
        return f"method:{owner}.{last}", "method"
    if suf == ".":
        return f"property:{owner}.{last}", "property"
    return None


class ExactLayer:
    def __init__(self, plugin):
        self.p = plugin
        self.b = plugin.b

    def apply(self, path: Path, st: dict) -> bool:
        idx = scipread.load(path)
        cdocs = {p: d for p, d in idx.docs.items() if p.endswith(".cs")}
        st["scip_documents"] = len(cdocs)
        if not cdocs:
            return False
        decl_pos = {}
        by_file = defaultdict(list)
        for d in self.p.decls.values():
            decl_pos[(d.file, d.line, d.name)] = d.id
            by_file[d.file].append(d)
        for n in self.b.nodes.values():
            if n.lang == "csharp" and n.file and n.line and n.name:
                decl_pos.setdefault((n.file, n.line, n.name), n.id)
        for d in self.p.decls.values():
            if d.kind == "constructor":
                cls = self.p.classes.get(d.cls or "")
                if cls is not None:
                    decl_pos.setdefault((d.file, d.line, cls.name), d.id)
        sym = {}
        matched = unmatched = 0
        for s, defs in idx.defs.items():
            mapped = csharp_ids(s)
            if not mapped:
                continue
            for rel, o in defs:
                if rel not in cdocs:
                    continue
                nid = self._match(rel, o, mapped, decl_pos, by_file)
                if nid is None:
                    unmatched += 1
                    if len(st.setdefault("scip_defs_unmatched_samples", [])) < 10:
                        st["scip_defs_unmatched_samples"].append(f"{rel}:{o.line + 1}:{o.col + 1} {mapped[0]}")
                    continue
                if mapped[1] == "property" and nid.startswith("property:"):
                    enum_id = "enum_case:" + nid.split(":", 1)[1]
                    if enum_id in self.b.nodes:
                        nid = enum_id
                if mapped[1] == "method" and nid.startswith("property:"):
                    pass
                # constructor mapped onto a class name line
                if mapped[1] == "constructor" and nid.startswith("class:"):
                    alt = "constructor:" + nid.split(":", 1)[1] + ".<init>"
                    if alt in self.b.nodes:
                        nid = alt
                sym[s] = nid
                matched += 1
        st["scip_defs_matched"] = matched
        st["scip_defs_unmatched"] = unmatched
        w = scipread.health_warning(Path(path).name, idx.occurrences, idx.positioned,
                                    None if not matched + unmatched else matched + unmatched, matched,
                                    "the C# declarations")
        if w:
            st["scip_warning"] = w
        covered = set(cdocs)
        heur = self._remove_heuristic(covered)
        exact = set()
        owners = self._owner_index(covered)
        for rel, doc in cdocs.items():
            for o in doc.occs:
                if o.roles & scipread.DEFINITION:
                    continue
                mapped = csharp_ids(o.symbol)
                if not mapped:
                    continue
                nid, kind = mapped
                dst = sym.get(o.symbol) or (nid if nid in self.b.nodes else None)
                if dst is None and kind == "property":
                    enum_id = "enum_case:" + nid.split(":", 1)[1]
                    dst = enum_id if enum_id in self.b.nodes else None
                    if dst:
                        kind = "enum_case"
                if dst is None and kind == "constructor":
                    cls = "class:" + nid.split(":", 1)[1].rsplit(".<init>", 1)[0]
                    if cls in self.b.nodes:
                        src = self._owner(owners, rel, o.line + 1)
                        if src and src != cls:
                            self.b.add_edge(src, cls, "INSTANTIATES", rel, o.line + 1, EXACT, source="scip")
                            exact.add((src, cls, "INSTANTIATES"))
                            if nid in self.b.nodes:
                                self.b.add_edge(src, nid, "CALLS", rel, o.line + 1, EXACT, source="scip",
                                                binding="constructor")
                                exact.add((src, nid, "CALLS"))
                            st["scip_references"] = st.get("scip_references", 0) + 1
                    else:
                        st["scip_refs_external"] = st.get("scip_refs_external", 0) + 1
                    continue
                if dst is None:
                    st["scip_refs_external"] = st.get("scip_refs_external", 0) + 1
                    continue
                src = self._owner(owners, rel, o.line + 1)
                if src is None or src == dst:
                    continue
                if kind == "method":
                    self.b.add_edge(src, dst, "CALLS", rel, o.line + 1, EXACT, source="scip")
                    exact.add((src, dst, "CALLS"))
                elif kind == "constructor":
                    cls = "class:" + dst.split(":", 1)[1].rsplit(".<init>", 1)[0]
                    if cls in self.b.nodes:
                        self.b.add_edge(src, cls, "INSTANTIATES", rel, o.line + 1, EXACT, source="scip")
                        exact.add((src, cls, "INSTANTIATES"))
                    self.b.add_edge(src, dst, "CALLS", rel, o.line + 1, EXACT, source="scip", binding="constructor")
                    exact.add((src, dst, "CALLS"))
                elif kind in ("property",):
                    self.b.add_edge(src, dst, "READS_PROP", rel, o.line + 1, EXACT, source="scip")
                elif kind == "enum_case":
                    self.b.add_edge(src, dst, "REFERENCES", rel, o.line + 1, EXACT, source="scip")
                elif kind == "class":
                    self.b.add_edge(src, dst, "USES_TYPE", rel, o.line + 1, EXACT, source="scip")
                else:
                    continue
                st["scip_references"] = st.get("scip_references", 0) + 1
        agree = len(heur & exact)
        st["exact_vs_heuristic"] = {
            "heuristic_edges": len(heur), "exact_edges": len(exact), "agree": agree,
            "precision": round(agree / len(heur), 3) if heur else None,
            "recall": round(agree / len(exact), 3) if exact else None}
        rep = getattr(self.p, "file_report", None) or {}
        seen = set(rep.get("seen") or covered)
        st["scip_files"] = len({f for f in covered & seen if f.endswith(".cs")})
        return True

    def _match(self, rel, o, mapped, decl_pos, by_file):
        nid, kind = mapped
        name = "<init>" if kind == "constructor" else nid.split(":", 1)[1].rsplit(".", 1)[-1]
        hit = decl_pos.get((rel, o.line + 1, name))
        if hit is not None:
            return hit
        if kind == "constructor":
            owner = nid.split(":", 1)[1].rsplit(".<init>", 1)[0]
            cls_name = owner.rsplit(".", 1)[-1]
            hit = decl_pos.get((rel, o.line + 1, cls_name))
            if hit is not None:
                return hit
        if kind in ("method", "constructor", "class", "property"):
            want = {"method": "method", "constructor": "constructor", "class": "class", "property": None}[kind]
            for d in by_file.get(rel, ()):
                if d.name == name and d.line <= o.line + 1 <= d.end:
                    if want and d.kind != want:
                        continue
                    return d.id
            if kind == "property":
                for n in self.b.nodes.values():
                    if n.lang == "csharp" and n.file == rel and n.name == name and n.line == o.line + 1:
                        return n.id
        if nid in self.b.nodes:
            return nid
        return None

    def _remove_heuristic(self, covered: set) -> set:
        out = set()
        for key, e in list(self.b.edges.items()):
            if e.file not in covered:
                continue
            if e.confidence not in (HEURISTIC,):
                continue
            if e.kind in CALL_KINDS or e.kind in ("READS_PROP", "WRITES_PROP", "USES_TYPE", "REFERENCES"):
                n = self.b.nodes.get(e.src)
                if n is not None and n.lang == "csharp":
                    if e.kind in CALL_KINDS:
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
        fid = f"file:csharp:{rel}"
        return fid if fid in self.b.nodes else None
