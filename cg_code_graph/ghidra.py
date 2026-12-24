"""Optional Ghidra headless integration (Stage 4).

When Ghidra is present (`CG_GHIDRA_HOME` or `analyzeHeadless` on PATH) and the
index was asked for it (`--ghidra` or `CG_GHIDRA=1`), each parsed binary is
imported and internal CALLS edges plus resolved dynamic-import names are added.
When Ghidra is absent the pass records a note and Stages 1–3 stay unchanged.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .core.env import get as cg_env
from .core.model import HEURISTIC, RESOLVED
from .plugins.binaries.plugin import library_id, normalize_lib

SCRIPT = r'''
# Ghidra headless post-script: dump functions, calls, and resolved import names as JSON.
# @category cg
import json
from ghidra.program.model.symbol import SourceType

out_path = getScriptArgs()[0] if getScriptArgs() else None
prog = currentProgram
fm = prog.getFunctionManager()
listing = prog.getListing()
refman = prog.getReferenceManager()
funcs = []
calls = []
imports = []
for f in fm.getFunctions(True):
    funcs.append({"name": f.getName(), "entry": str(f.getEntryPoint())})
    for ref in refman.getReferencesFrom(f.getEntryPoint()):
        pass
    body = f.getBody()
    it = listing.getInstructions(body, True)
    while it.hasNext():
        ins = it.next()
        for ref in ins.getReferencesFrom():
            if ref.getReferenceType().isCall():
                dest = ref.getToAddress()
                tf = fm.getFunctionAt(dest)
                calls.append({"src": f.getName(), "dst": tf.getName() if tf else str(dest),
                              "addr": str(ins.getAddress())})
st = prog.getSymbolTable()
for sym in st.getExternalSymbols():
    lib = None
    try:
        lib = sym.getParentNamespace().getName()
    except Exception:
        lib = None
    imports.append({"library": lib, "symbol": sym.getName()})
blob = {"functions": funcs, "calls": calls, "imports": imports}
if out_path:
    open(out_path, "w").write(json.dumps(blob))
else:
    print(json.dumps(blob))
'''


def find_analyze_headless() -> str | None:
    home = cg_env("GHIDRA_HOME") or os.environ.get("GHIDRA_HOME") or os.environ.get("CG_GHIDRA_HOME")
    candidates = []
    if home:
        root = Path(home)
        candidates.extend([
            root / "support" / "analyzeHeadless",
            root / "support" / "analyzeHeadless.bat",
            root / "analyzeHeadless",
        ])
    which = shutil.which("analyzeHeadless") or shutil.which("analyzeHeadless.bat")
    if which:
        candidates.append(Path(which))
    for c in candidates:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return str(c)
        if c and Path(c).is_file():
            return str(c)
    return None


def ghidra_status() -> dict:
    path = find_analyze_headless()
    return {
        "available": bool(path),
        "path": path,
        "home": cg_env("GHIDRA_HOME") or os.environ.get("CG_GHIDRA_HOME") or os.environ.get("GHIDRA_HOME"),
    }


def wanted(project) -> bool:
    if (project.options or {}).get("ghidra"):
        return True
    flag = (cg_env("GHIDRA") or os.environ.get("CG_GHIDRA") or "").strip().lower()
    return flag in {"1", "true", "yes", "on"}


def apply(project, builder) -> dict:
    status = ghidra_status()
    if not wanted(project):
        return {"status": "skipped", "reason": "Ghidra is opt-in (`cg index --ghidra` or CG_GHIDRA=1)",
                **status}
    if not status["available"]:
        return {"status": "skipped",
                "reason": "Ghidra analyzeHeadless not found (set CG_GHIDRA_HOME or put analyzeHeadless on PATH)",
                **status}
    binaries = [n for n in builder.nodes.values() if n.kind == "binary" and n.file]
    if not binaries:
        return {"status": "ok", "binaries": 0, "calls": 0, "imports": 0, **status}
    root = Path(project.root)
    calls = imports = 0
    notes = []
    for node in binaries:
        path = root / node.file
        if not path.is_file():
            notes.append(f"{node.file}: missing on disk")
            continue
        blob, err = _run_one(status["path"], path)
        if err:
            notes.append(f"{node.file}: {err}")
            continue
        c, i = _ingest(builder, node, blob)
        calls += c
        imports += i
    return {"status": "ok", "binaries": len(binaries), "calls": calls, "imports": imports,
            "notes": notes, **status}


def _run_one(headless: str, binary: Path) -> tuple[dict | None, str | None]:
    with tempfile.TemporaryDirectory(prefix="cg-ghidra-") as tmp:
        tmp_p = Path(tmp)
        script = tmp_p / "cg_export.py"
        script.write_text(SCRIPT, encoding="utf-8")
        out = tmp_p / "out.json"
        proj = tmp_p / "proj"
        proj.mkdir()
        cmd = [headless, str(proj), "cg", "-import", str(binary),
               "-scriptPath", str(tmp_p), "-postScript", "cg_export.py", str(out),
               "-deleteProject"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=int(cg_env("GHIDRA_TIMEOUT") or 180))
        except (OSError, subprocess.TimeoutExpired) as ex:
            return None, str(ex)
        if out.is_file():
            try:
                return json.loads(out.read_text(encoding="utf-8")), None
            except json.JSONDecodeError as ex:
                return None, f"bad Ghidra JSON: {ex}"
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip().splitlines()
        return None, err[-1] if err else f"exit {proc.returncode}"


def _ingest(builder, binary_node, blob: dict) -> tuple[int, int]:
    rel = binary_node.file
    fn_ids = {}
    for fn in blob.get("functions") or []:
        name = fn.get("name") or "unnamed"
        nid = builder.add_node("function", f"binary:{rel}#{name}", name=name, file=rel, lang="binary",
                               attrs={"binary": rel, "ghidra": True, "entry": fn.get("entry")})
        fn_ids[name] = nid
        builder.add_edge(binary_node.id, nid, "CONTAINS", file=rel, confidence=RESOLVED)
    n_calls = 0
    for c in blob.get("calls") or []:
        src = fn_ids.get(c.get("src"))
        dst_name = c.get("dst")
        dst = fn_ids.get(dst_name)
        if src and dst:
            builder.add_edge(src, dst, "CALLS", file=rel, confidence=RESOLVED, via="ghidra")
            n_calls += 1
        elif src and dst_name:
            # resolved dynamic import or external
            lid = library_id("unknown", dst_name)
            builder.add_node("library", lid.split(":", 1)[1], name=dst_name, lang="binary",
                             attrs={"symbol": dst_name, "external": True, "ghidra": True})
            builder.add_edge(src, lid, "CALLS_LIBRARY", file=rel, confidence=RESOLVED, via="ghidra")
            n_calls += 1
    n_imp = 0
    for imp in blob.get("imports") or []:
        lib = normalize_lib(imp.get("library") or "unknown")
        sym = imp.get("symbol")
        if not sym:
            continue
        lid = library_id(lib, sym)
        builder.add_node("library", lid.split(":", 1)[1], name=sym, lang="binary",
                         attrs={"library": lib, "symbol": sym, "external": True, "ghidra": True})
        builder.add_edge(binary_node.id, lid, "IMPORTS", file=rel, confidence=RESOLVED, via="ghidra")
        n_imp += 1
    return n_calls, n_imp
